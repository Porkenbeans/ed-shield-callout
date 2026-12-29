#!/usr/bin/env python3
# ED Shield Callout - Copyright (C) 2026 Porkenbeans
# SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
"""ED Shield Callout - speaks Elite Dangerous shield percentages over TTS.

Elite Dangerous only announces shields online / offline. The exact shield
percentage is not in the Journal or Status.json; it lives in the player ship's
``DefenceSystem`` component inside the game's read-only process memory.

This tool attaches to ``EliteDangerous64.exe`` with ``OpenProcess`` /
``ReadProcessMemory`` (no injection, no writes), locates the player's
``DefenceSystem`` through Cobra's 1-hop ``.data`` component pool, and
announces warnings as shields drop in 10% steps (90%, 80%, 70%, 60%, 50%, 40%,
30%, 20%, 10% - "Shields are at 90 percent" and so on), recovery callouts as
shields regenerate (25%, 50%, 75%, 100%), and hull alerts as hull drops in the
same 10% steps (90% down to 10%, "Hull is at 90 percent" and so on). An optional
click-through HUD overlay (``hud.enabled`` in config.json, or ``--hud``) mirrors
the same state on screen: live shield %, MJ, hull, armed thresholds and toasts.

Memory layout data is derived from the open-source EliteDangerousAccess project
(GPL-3.0-or-later) verified build profiles: pools, vtables, slab layout and
Cobra XOR-float fields.

Usage:
    python ed_shield_callout.py                 live mode (attach to the game)
    python ed_shield_callout.py --diagnose      one-shot diagnostic dump
    python ed_shield_callout.py --once          print one locked shield reading
    python ed_shield_callout.py --simulate 100,89*2,79*2,69*2,59*2
    python ed_shield_callout.py --simulate-hull 100,89*2,79*2,69*2
    python ed_shield_callout.py --test-tts      speak a test line through Kokoro/Piper and exit
    python ed_shield_callout.py --list-voices   list available Kokoro and Piper voices
    python ed_shield_callout.py --pick-voice    audition voices and save your favourite
    python ed_shield_callout.py --voice bella   use a voice for one run without editing config.json

Under pythonw.exe (or with --tray) live mode shows no console window: it runs
silently in the background with a system-tray icon for test / voice / quit.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import errno
import hashlib
import json
import math
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterator

APP_NAME = "ED Shield Callout"
APP_VERSION = "1.5.7"
APP_COPYRIGHT = "Copyright (C) 2026 Porkenbeans"
APP_LICENSE = "GPL-3.0-or-later"
APP_URL = "https://github.com/Porkenbeans/ed-shield-callout"
GAME_EXE = "EliteDangerous64.exe"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "config.json"

USER_PTR_MIN = 0x10000
USER_PTR_MAX = 1 << 47

# ---------------------------------------------------------------------------
# Build profiles (EliteDangerous64.exe keyed by SHA-256 of the exe on disk)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ComponentPoolSpec:
    """1-hop Cobra ``.data`` component pool descriptor."""

    name: str
    pool_rva: int
    vtable_rva: int
    slab_offset: int = 0x30
    instance_offset: int = 0x80


@dataclass(frozen=True)
class BuildProfile:
    build_id: str
    game_version: str
    fuel: ComponentPoolSpec
    defence: ComponentPoolSpec
    status: ComponentPoolSpec


BUILD_PROFILES: dict[str, BuildProfile] = {
    "b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae": BuildProfile(
        build_id="b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae",
        game_version="4.5.0.2 (Odyssey)",
        fuel=ComponentPoolSpec("FuelManager", 0x6096E00, 0x55C5D70),
        defence=ComponentPoolSpec("DefenceSystem", 0x606DCC0, 0x53EBA38),
        status=ComponentPoolSpec("StatusManager", 0x60730E0, 0x53EE170),
    ),
}

# Shared struct offsets inside each component instance (same across profiles).
COMP_ENTITY_OFFSET = 0x38
SLAB_SIZE_HDR_OFFSET = 0x48
MIN_SLAB_BYTES = 0x1000
MAX_SLAB_BYTES = 0x10000
SLAB_READ_CHUNK = 0x1000

# FuelManager (0x280-byte validator buffer)
FUEL_MAIN_CAP_OFF = 0x168
FUEL_MAIN_CUR_OFF = 0x188
FUEL_RES_CAP_OFF = 0x1A8
FUEL_RES_CUR_OFF = 0x1C8
FUEL_BURN_F64_OFF = 0x240
FUEL_SLOT_SIZE = 0x280

# DefenceSystem
DEF_SHIELD_RATIO_OFF = 0x638
DEF_SHIELD_MAX_MJ_OFF = 0x658
DEF_HULL_MAX_F32_OFF = 0x688
DEF_HULL_RATIO_OFF = 0x698
DEF_SLOT_SIZE = 0x6B0
RATIO_TOLERANCE = 0.0005

# StatusManager (ExternalToolsDataStore component)
STATUS_FLAGS_BASE = 0x98      # 32 x u8 -> Flags bits 0..31
STATUS_FLAGS2_BASE = 0xB8     # 24 x u8 -> Flags2 bits 0..23
STATUS_FUEL_MAIN_OFF = 0x118  # raw f32
STATUS_FUEL_RES_OFF = 0x11C   # raw f32
STATUS_READ_SIZE = 0x140
STATUS_FLAG_SHIELDS_UP = 1 << 3


# ---------------------------------------------------------------------------
# Low-level decoders
# ---------------------------------------------------------------------------


def _u64(buf: bytes, offset: int = 0) -> int:
    return struct.unpack_from("<Q", buf, offset)[0]


def _is_plausible_ptr(addr: int) -> bool:
    return isinstance(addr, int) and USER_PTR_MIN <= addr < USER_PTR_MAX and (addr & 7) == 0


def decode_xor_float(buf: bytes, offset: int) -> float | None:
    """Decode a Cobra 64-bit XOR-masked float: bits = (raw >> 32) ^ (raw & 0xFFFFFFFF)."""
    if offset < 0 or offset + 8 > len(buf):
        return None
    raw = struct.unpack_from("<Q", buf, offset)[0]
    bits = ((raw >> 32) ^ (raw & 0xFFFFFFFF)) & 0xFFFFFFFF
    val = struct.unpack("<f", struct.pack("<I", bits))[0]
    return float(val) if math.isfinite(val) else None


def encode_xor_float(value: float, mask: int = 0xA5A51234) -> bytes:
    """Encode a float the way Cobra stores it (used by tests and simulators)."""
    bits = struct.unpack("<I", struct.pack("<f", float(value)))[0]
    mask &= 0xFFFFFFFF
    return struct.pack("<Q", (mask << 32) | (bits ^ mask))


def _unit_ratio(value: float | None) -> float | None:
    if value is None:
        return None
    if -RATIO_TOLERANCE <= value <= 1.0 + RATIO_TOLERANCE:
        return max(0.0, min(1.0, float(value)))
    return None


@dataclass(frozen=True)
class FuelView:
    main_current: float
    main_capacity: float
    reservoir_current: float
    reservoir_capacity: float
    burn_rate: float | None


@dataclass(frozen=True)
class DefenceView:
    shield_ratio: float | None
    shield_max_mj: float | None
    hull_ratio: float | None
    hull_max: float | None


@dataclass(frozen=True)
class LiveStatus:
    fuel_main: float
    fuel_reservoir: float
    flags: int
    fuel_hint: tuple[float, float] | None
    received_at: float

    @property
    def shields_up(self) -> bool:
        return bool(self.flags & STATUS_FLAG_SHIELDS_UP)


@dataclass(frozen=True)
class FuelCandidate:
    slab: int
    offset: int
    entity: int
    view: FuelView
    score: int = 0


@dataclass(frozen=True)
class DefenceCandidate:
    slab: int
    offset: int
    entity: int
    view: DefenceView

    @property
    def slot(self) -> int:
        return self.slab + self.offset


@dataclass(frozen=True)
class ShieldSample:
    ratio: float
    hull_ratio: float | None
    shield_max_mj: float | None
    hull_max: float | None
    entity: int
    slot_addr: int
    timestamp: float


# Structured announcement categories (carried as metadata; never guessed from text).
ANNOUNCE_CRITICAL_HULL = "critical_hull"
ANNOUNCE_CRITICAL_OFFLINE = "critical_shield_offline"
ANNOUNCE_SHIELD_WARNING = "shield_warning"
ANNOUNCE_HULL_WARNING = "hull_warning"
ANNOUNCE_SHIELD_RECOVERY = "shield_recovery"
ANNOUNCE_SHIELD_COUNTDOWN = "shield_countdown"
ANNOUNCE_MANUAL = "manual"

ANNOUNCE_PRIORITY: dict[str, int] = {
    ANNOUNCE_CRITICAL_OFFLINE: 100,
    ANNOUNCE_CRITICAL_HULL: 95,
    ANNOUNCE_SHIELD_WARNING: 80,
    ANNOUNCE_HULL_WARNING: 70,
    ANNOUNCE_SHIELD_RECOVERY: 50,
    ANNOUNCE_SHIELD_COUNTDOWN: 40,
    ANNOUNCE_MANUAL: 30,
}

# When drop_stale is on, an incoming announcement replaces only older queued
# announcements in these categories. Critical categories never appear in a
# routine category's set, so routine speech can never discard a critical alert.
_ANNOUNCE_SUPERSEDES: dict[str, frozenset[str]] = {
    ANNOUNCE_CRITICAL_HULL: frozenset({ANNOUNCE_HULL_WARNING, ANNOUNCE_CRITICAL_HULL}),
    ANNOUNCE_CRITICAL_OFFLINE: frozenset({
        ANNOUNCE_CRITICAL_OFFLINE, ANNOUNCE_SHIELD_WARNING, ANNOUNCE_SHIELD_COUNTDOWN,
        ANNOUNCE_SHIELD_RECOVERY,
    }),
    ANNOUNCE_SHIELD_WARNING: frozenset({
        ANNOUNCE_SHIELD_WARNING, ANNOUNCE_SHIELD_COUNTDOWN, ANNOUNCE_SHIELD_RECOVERY,
    }),
    ANNOUNCE_HULL_WARNING: frozenset({ANNOUNCE_HULL_WARNING}),
    ANNOUNCE_SHIELD_RECOVERY: frozenset({ANNOUNCE_SHIELD_RECOVERY, ANNOUNCE_SHIELD_COUNTDOWN}),
    ANNOUNCE_SHIELD_COUNTDOWN: frozenset({
        ANNOUNCE_SHIELD_COUNTDOWN, ANNOUNCE_SHIELD_WARNING, ANNOUNCE_SHIELD_RECOVERY,
    }),
    ANNOUNCE_MANUAL: frozenset({ANNOUNCE_MANUAL}),
}


@dataclass(frozen=True)
class Announcement:
    text: str
    category: str = ANNOUNCE_MANUAL


@dataclass(frozen=True)
class _PendingSpeech:
    text: str
    category: str
    priority: int
    seq: int


@dataclass
class _SpeechTurn:
    category: str
    started: bool = False
    cancelled: bool = False


def _begin_speech(cv: threading.Condition, abort: threading.Event, turn: _SpeechTurn | None) -> bool:
    """Commit to playback at the boundary between preparation and audio output."""
    with cv:
        if abort.is_set() or (turn is not None and turn.cancelled):
            return False
        if turn is not None:
            turn.started = True
        return True


def _discard_combat(pending: list[_PendingSpeech], turn: _SpeechTurn | None) -> int:
    """Remove combat speech, including a line still preparing (caller holds the queue lock)."""
    keep = [item for item in pending if item.category == ANNOUNCE_MANUAL]
    dropped = len(pending) - len(keep)
    pending[:] = keep
    if turn is not None and turn.category != ANNOUNCE_MANUAL:
        dropped += int(not turn.started and not turn.cancelled)
        # A line already playing may finish, but don't let it retry after a swap.
        turn.cancelled = True
    return dropped


MAX_PENDING_SPEECH = 24


def _queue_announcement(pending: list[_PendingSpeech], text: str, category: str, *,
                        drop_stale: bool, seq: int,
                        max_pending: int = MAX_PENDING_SPEECH) -> None:
    """Insert an announcement into ``pending`` (caller holds the engine lock).

    With ``drop_stale`` the queue keeps the most relevant pending lines:
    newer lines replace older lines in the categories they supersede, critical
    alerts survive routine speech, and remaining lines play highest-priority
    first (arrival order breaks ties). Without ``drop_stale`` it is strict FIFO.
    """
    cat = category if category in ANNOUNCE_PRIORITY else ANNOUNCE_MANUAL
    item = _PendingSpeech(text, cat, ANNOUNCE_PRIORITY[cat], seq)
    if not drop_stale:
        while len(pending) >= max_pending:
            pending.pop(0)
        pending.append(item)
        return
    superseded = _ANNOUNCE_SUPERSEDES.get(cat, frozenset({ANNOUNCE_MANUAL}))
    pending[:] = [p for p in pending if p.category not in superseded]
    pending.append(item)
    pending.sort(key=lambda p: (-p.priority, p.seq))
    floor = ANNOUNCE_PRIORITY[ANNOUNCE_CRITICAL_HULL]
    while len(pending) > max_pending:
        victim = next((i for i in range(len(pending) - 1, -1, -1)
                       if pending[i].priority < floor), None)
        if victim is None:
            break
        pending.pop(victim)


def parse_fuel(buf: bytes) -> FuelView | None:
    if len(buf) < FUEL_BURN_F64_OFF + 8:
        return None
    main_cap = decode_xor_float(buf, FUEL_MAIN_CAP_OFF)
    main_cur = decode_xor_float(buf, FUEL_MAIN_CUR_OFF)
    res_cap = decode_xor_float(buf, FUEL_RES_CAP_OFF)
    res_cur = decode_xor_float(buf, FUEL_RES_CUR_OFF)
    if main_cap is None or main_cur is None or res_cap is None or res_cur is None:
        return None
    if not (0.0 <= main_cur <= 2000.0 and 0.0 <= main_cap <= 2000.0):
        return None
    if not (0.0 <= res_cur <= 50.0 and 0.0 <= res_cap <= 50.0):
        return None
    burn_raw = struct.unpack_from("<d", buf, FUEL_BURN_F64_OFF)[0]
    burn = float(burn_raw) if math.isfinite(burn_raw) and 0.0 <= burn_raw <= 10.0 else None
    return FuelView(main_cur, main_cap, res_cur, res_cap, burn)


def parse_defence(buf: bytes) -> DefenceView | None:
    if len(buf) < DEF_SLOT_SIZE:
        return None
    shield = _unit_ratio(decode_xor_float(buf, DEF_SHIELD_RATIO_OFF))
    shield_mj_raw = decode_xor_float(buf, DEF_SHIELD_MAX_MJ_OFF)
    shield_mj = shield_mj_raw if shield_mj_raw is not None and 0.0 <= shield_mj_raw <= 1e6 else None
    hull = _unit_ratio(decode_xor_float(buf, DEF_HULL_RATIO_OFF))
    hull_max_raw = struct.unpack_from("<f", buf, DEF_HULL_MAX_F32_OFF)[0]
    hull_max = float(hull_max_raw) if math.isfinite(hull_max_raw) and 1.0 <= hull_max_raw <= 1e6 else None
    # A live ship always has a valid hull maximum (or at least positive max shields);
    # a zero-filled or overwritten struct must never pass as a candidate.
    if hull_max is None and not (shield_mj is not None and shield_mj > 0.0):
        return None
    if shield is None and hull is None and shield_mj is None and hull_max is None:
        return None
    return DefenceView(shield_ratio=shield, shield_max_mj=shield_mj, hull_ratio=hull, hull_max=hull_max)


def parse_status(buf: bytes) -> LiveStatus | None:
    if len(buf) < STATUS_READ_SIZE:
        return None
    fb = buf[STATUS_FLAGS_BASE:STATUS_FLAGS_BASE + 56]
    flags = 0
    for i in range(32):
        if fb[i]:
            flags |= 1 << i
    fuel_main = struct.unpack_from("<f", buf, STATUS_FUEL_MAIN_OFF)[0]
    fuel_res = struct.unpack_from("<f", buf, STATUS_FUEL_RES_OFF)[0]
    if not (math.isfinite(fuel_main) and math.isfinite(fuel_res)):
        return None
    if not (-0.001 <= fuel_main <= 2000.0 and -0.001 <= fuel_res <= 50.0):
        return None
    fuel_main = max(0.0, float(fuel_main))
    fuel_res = max(0.0, float(fuel_res))
    hint = (fuel_main, fuel_res) if (fuel_main > 1e-6 or fuel_res > 1e-6) else None
    return LiveStatus(fuel_main=fuel_main, fuel_reservoir=fuel_res, flags=flags,
                      fuel_hint=hint, received_at=time.monotonic())


def fuel_matches_player(view: FuelView, hint: tuple[float, float] | None) -> bool:
    """EDA's player-entity rule: match live main fuel; burn or reservoir confirms."""
    if hint is None:
        return True
    if abs(view.main_current - hint[0]) > 0.05:
        return False
    if view.burn_rate is not None and view.burn_rate > 1e-7:
        return True
    return abs(view.reservoir_current - hint[1]) <= 0.05


def score_fuel_candidate(view: FuelView, hint: tuple[float, float] | None) -> int:
    score = 0
    if view.burn_rate is not None and view.burn_rate > 1e-7:
        score += 4
    if hint is not None:
        if abs(view.main_current - hint[0]) <= 0.05:
            score += 4
        if abs(view.reservoir_current - hint[1]) <= 0.05:
            score += 2
    return score


# ---------------------------------------------------------------------------
# Win32 process memory (read-only OpenProcess + ReadProcessMemory)
# ---------------------------------------------------------------------------

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
STILL_ACTIVE = 259
CREATE_NO_WINDOW = 0x08000000
ERROR_BAD_LENGTH = 24


class MemoryReadError(RuntimeError):
    """A ReadProcessMemory call failed (page unreadable, region vanished, etc.)."""


class ProcessExited(RuntimeError):
    """The game process is gone."""


if os.name == "nt":
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("th32ModuleID", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("GlblcntUsage", wintypes.DWORD),
            ("ProccntUsage", wintypes.DWORD),
            ("modBaseAddr", ctypes.c_void_p),
            ("modBaseSize", wintypes.DWORD),
            ("hModule", wintypes.HMODULE),
            ("szModule", wintypes.WCHAR * 256),
            ("szExePath", wintypes.WCHAR * 260),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    _k32.Module32FirstW.restype = wintypes.BOOL
    _k32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    _k32.Module32NextW.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _k32.ReadProcessMemory.restype = wintypes.BOOL
    _k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetExitCodeProcess.restype = wintypes.BOOL
else:  # pragma: no cover - the tool targets Windows
    _k32 = None


def _require_windows() -> None:
    if os.name != "nt" or _k32 is None:
        raise RuntimeError("This feature requires Windows (Elite Dangerous is Windows-only).")


class ProcessMemory:
    """Read-only handle to the game process and its main module."""

    def __init__(self, pid: int, handle: int, exe_path: str, module_base: int, module_size: int):
        self.pid = pid
        self.handle = handle
        self.exe_path = exe_path
        self.module_base = module_base
        self.module_size = module_size
        self._closed = False

    @classmethod
    def open(cls, pid: int) -> "ProcessMemory":
        _require_windows()
        handle = _k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            raise OSError(err, f"OpenProcess(pid={pid}) failed: {ctypes.FormatError(err)}")
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if not _k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                err = ctypes.get_last_error()
                raise OSError(err, f"QueryFullProcessImageNameW failed: {ctypes.FormatError(err)}")
            exe_path = buf.value
            base, mod_size = cls._find_main_module(pid)
            if not base:
                raise OSError(0, f"Could not find {GAME_EXE} module in pid {pid}")
            return cls(pid, handle, exe_path, base, mod_size)
        except Exception:
            _k32.CloseHandle(handle)
            raise

    @staticmethod
    def _find_main_module(pid: int) -> tuple[int, int]:
        target = GAME_EXE.lower()
        for _ in range(4):
            snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
            if snap == INVALID_HANDLE_VALUE:
                err = ctypes.get_last_error()
                if err == ERROR_BAD_LENGTH:
                    time.sleep(0.05)
                    continue
                raise OSError(err, f"CreateToolhelp32Snapshot(modules) failed: {ctypes.FormatError(err)}")
            try:
                entry = MODULEENTRY32W()
                entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
                ok = _k32.Module32FirstW(snap, ctypes.byref(entry))
                while ok:
                    if entry.szModule.lower() == target:
                        return int(entry.modBaseAddr or 0), int(entry.modBaseSize)
                    ok = _k32.Module32NextW(snap, ctypes.byref(entry))
            finally:
                _k32.CloseHandle(snap)
            break
        return 0, 0

    def read(self, address: int, size: int) -> bytes:
        if self._closed:
            raise ProcessExited("process handle is closed")
        if size <= 0:
            return b""
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t(0)
        ok = _k32.ReadProcessMemory(self.handle, ctypes.c_void_p(address), buf, size, ctypes.byref(got))
        if not ok or got.value != size:
            if not self.alive():
                raise ProcessExited("EliteDangerous64.exe exited")
            err = ctypes.get_last_error()
            raise MemoryReadError(f"ReadProcessMemory(0x{address:X}, {size}) failed: {ctypes.FormatError(err)}")
        return buf.raw[:got.value]

    def alive(self) -> bool:
        if self._closed or not self.handle:
            return False
        code = wintypes.DWORD(0)
        if not _k32.GetExitCodeProcess(self.handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self.handle:
                _k32.CloseHandle(self.handle)
                self.handle = 0

    def __enter__(self) -> "ProcessMemory":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def find_game_pids(exe_name: str = GAME_EXE) -> list[int]:
    _require_windows()
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return []
    pids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == exe_name.lower():
                pids.append(int(entry.th32ProcessID))
            ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return pids


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Cobra component pool scanning + player ship lock
# ---------------------------------------------------------------------------


def scan_fuel_candidates(reader: Any, profile: BuildProfile, slab: int, buf: bytes,
                         hint: tuple[float, float] | None) -> list[FuelCandidate]:
    expected_vt = reader.module_base + profile.fuel.vtable_rva
    start = profile.fuel.instance_offset
    limit = len(buf) - FUEL_SLOT_SIZE
    out: list[FuelCandidate] = []
    for off in range(start, max(start, limit + 1), 8):
        if _u64(buf, off) != expected_vt:
            continue
        entity = _u64(buf, off + COMP_ENTITY_OFFSET)
        if not _is_plausible_ptr(entity):
            continue
        view = parse_fuel(buf[off:off + FUEL_SLOT_SIZE])
        if view is None:
            continue
        out.append(FuelCandidate(slab, off, entity, view, score_fuel_candidate(view, hint)))
    return out


def scan_defence_candidates(reader: Any, profile: BuildProfile, slab: int,
                            buf: bytes) -> list[DefenceCandidate]:
    expected_vt = reader.module_base + profile.defence.vtable_rva
    start = profile.defence.instance_offset
    limit = len(buf) - DEF_SLOT_SIZE
    out: list[DefenceCandidate] = []
    for off in range(start, max(start, limit + 1), 8):
        if _u64(buf, off) != expected_vt:
            continue
        entity = _u64(buf, off + COMP_ENTITY_OFFSET)
        if not _is_plausible_ptr(entity):
            continue
        view = parse_defence(buf[off:off + DEF_SLOT_SIZE])
        if view is None or view.shield_ratio is None:
            continue
        out.append(DefenceCandidate(slab, off, entity, view))
    return out


class ShieldMemoryReader:
    """Locates and polls the player ship's DefenceSystem shield ratio."""

    RELOCK_INTERVAL_S = 0.35
    STATUS_STALE_S = 3.0

    def __init__(self, reader: Any, profile: BuildProfile, *,
                 log_info: Any = None, log_debug: Any = None):
        self.reader = reader
        self.profile = profile
        self._log_info = log_info or (lambda _msg: None)
        self._log_debug = log_debug or (lambda _msg: None)
        self._fuel_slot: tuple[int, int] | None = None
        self._def_slot: tuple[int, int] | None = None
        self._status_slot: int | None = None
        self.entity = 0
        self.lock_generation = 0
        self.live_status: LiveStatus | None = None
        self.cached_fuel: FuelView | None = None
        self.fuel_check_interval_s = 0.5
        self._next_lock_at = 0.0
        self._last_fuel_check = 0.0
        self._invalid_since = 0.0
        self._lock_problem = ""
        self._lock_problem_logged = ""
        self._lock_problem_at = 0.0
        self._def_slab_problem = ""

    LOCK_RELOG_S = 30.0
    LOCK_PROBLEM_MIN_INTERVAL_S = 5.0

    @property
    def locked(self) -> bool:
        return self._def_slot is not None

    # -- logging helper ------------------------------------------------------
    def _note_problem(self, msg: str) -> None:
        """Log a lock problem without flooding: at most one line per 5 s,
        and the same message repeats only every 30 s."""
        now = time.monotonic()
        self._lock_problem = msg
        elapsed = now - self._lock_problem_at
        if msg == self._lock_problem_logged:
            if elapsed < self.LOCK_RELOG_S:
                return
        elif elapsed < self.LOCK_PROBLEM_MIN_INTERVAL_S:
            return
        self._log_info(f"Waiting to lock: {msg}")
        self._lock_problem_logged = msg
        self._lock_problem_at = now

    # -- low-level reads -----------------------------------------------------
    def _ptr(self, address: int) -> int:
        return _u64(self.reader.read(address, 8))

    def _slab_base(self, spec: ComponentPoolSpec) -> int | None:
        anchor = self.reader.module_base + spec.pool_rva + spec.slab_offset
        try:
            slab = self._ptr(anchor)
        except MemoryReadError:
            return None
        return slab if _is_plausible_ptr(slab) else None

    def _read_slab(self, slab: int, default_size: int = MAX_SLAB_BYTES) -> bytes | None:
        size = default_size
        try:
            hdr = self.reader.read(slab, 0x50)
            if len(hdr) >= 0x50:
                raw_sz = _u64(hdr, SLAB_SIZE_HDR_OFFSET)
                if MIN_SLAB_BYTES <= raw_sz <= MAX_SLAB_BYTES:
                    size = int(raw_sz)
        except MemoryReadError:
            pass
        parts: list[bytes] = []
        off = 0
        while off < size:
            n = min(SLAB_READ_CHUNK, size - off)
            try:
                parts.append(self.reader.read(slab + off, n))
            except MemoryReadError:
                if off >= MIN_SLAB_BYTES:
                    break
                return None
            off += n
        return b"".join(parts) if parts else None

    # -- live StatusManager probe --------------------------------------------
    def _refresh_live_status(self) -> LiveStatus | None:
        mb = self.reader.module_base
        spec = self.profile.status
        expected_vt = mb + spec.vtable_rva
        if self._status_slot is not None:
            raw: bytes | None
            try:
                raw = self.reader.read(self._status_slot, STATUS_READ_SIZE)
            except MemoryReadError:
                raw = None
            if raw is not None and len(raw) == STATUS_READ_SIZE and _u64(raw, 0) == expected_vt:
                st = parse_status(raw)
                if st is not None:
                    self.live_status = st
                    return st
            # The cached StatusManager slot vanished, moved or failed validation:
            # drop the cached reference so the slab rescan below can reacquire it.
            self._status_slot = None
            self.live_status = None
        slab = self._slab_base(spec)
        if slab is None:
            return None
        buf = self._read_slab(slab, default_size=0x8000)
        if buf is None:
            return None
        start = spec.instance_offset
        limit = len(buf) - STATUS_READ_SIZE
        for off in range(start, max(start, limit + 1), 8):
            if _u64(buf, off) != expected_vt:
                continue
            st = parse_status(buf[off:off + STATUS_READ_SIZE])
            if st is not None:
                self._status_slot = slab + off
                self.live_status = st
                return st
        return None

    def _current_hint(self, fallback_hint: tuple[float, float] | None) -> tuple[float, float] | None:
        st = self.live_status
        if st is not None and st.fuel_hint is not None:
            if time.monotonic() - st.received_at <= self.STATUS_STALE_S:
                return st.fuel_hint
        return fallback_hint

    # -- candidate resolution ------------------------------------------------
    def _resolve_fuel(
        self, hint: tuple[float, float] | None,
    ) -> tuple[tuple[int, FuelCandidate] | None, str, bool]:
        """Resolve fuel identity; the last result allows fallback only if data is unavailable."""
        spec = self.profile.fuel
        anchor = self.reader.module_base + spec.pool_rva + spec.slab_offset
        slab = self._slab_base(spec)
        if slab is None:
            return None, f"FuelManager pool pointer at 0x{anchor:X} is not a valid heap pointer", True
        buf = self._read_slab(slab)
        if buf is None:
            return None, f"FuelManager slab at 0x{slab:X} is unreadable", True
        cands = scan_fuel_candidates(self.reader, self.profile, slab, buf, hint)
        if not cands:
            return None, (f"no valid FuelManager slot in slab 0x{slab:X} "
                          f"({len(buf)} bytes scanned)"), True
        eligible = [c for c in cands if fuel_matches_player(c.view, hint)]
        if not eligible:
            return None, "no FuelManager candidate matches the current player fuel", False
        best = max(eligible, key=lambda c: c.score)
        tied = {c.entity for c in eligible if c.score == best.score}
        if len(tied) > 1:
            return None, (f"{len(tied)} FuelManager candidates tie for the player ship "
                          f"(score {best.score})"), False
        return (slab, best), "", False

    def _scan_defence_slab(self) -> tuple[int, bytes] | None:
        spec = self.profile.defence
        anchor = self.reader.module_base + spec.pool_rva + spec.slab_offset
        slab = self._slab_base(spec)
        if slab is None:
            self._def_slab_problem = f"DefenceSystem pool pointer at 0x{anchor:X} is not a valid heap pointer"
            return None
        buf = self._read_slab(slab)
        if buf is None:
            self._def_slab_problem = f"DefenceSystem slab at 0x{slab:X} is unreadable"
            return None
        self._def_slab_problem = ""
        return slab, buf

    def _defence_for_entity(self, entity: int) -> tuple[DefenceCandidate | None, str]:
        found = self._scan_defence_slab()
        if found is None:
            return None, self._def_slab_problem
        slab, buf = found
        cands = scan_defence_candidates(self.reader, self.profile, slab, buf)
        matches = [c for c in cands if c.entity == entity]
        if not matches:
            return None, (f"no DefenceSystem slot for player entity 0x{entity:X} yet "
                          f"(slab 0x{slab:X}, {len(cands)} valid candidates)")
        return matches[0], ""

    # -- lock lifecycle ------------------------------------------------------
    def _lock(self, fallback_hint: tuple[float, float] | None) -> None:
        self._fuel_slot = None
        self._def_slot = None
        self.cached_fuel = None
        self._refresh_live_status()
        hint = self._current_hint(fallback_hint)
        fuel_res, fuel_problem, allow_fallback = self._resolve_fuel(hint)
        if fuel_res is not None:
            fuel_slab, fuel_cand = fuel_res
            self._fuel_slot = (fuel_slab, fuel_cand.offset)
            self.cached_fuel = fuel_cand.view
            cand, def_problem = self._defence_for_entity(fuel_cand.entity)
            if cand is not None:
                self._set_locked(cand, via_fallback=False)
            else:
                self._note_problem(def_problem)
            return
        if not allow_fallback:
            self._note_problem(fuel_problem)
            return
        found = self._scan_defence_slab()
        if found is None:
            self._note_problem(fuel_problem or self._def_slab_problem)
            return
        slab, buf = found
        cands = scan_defence_candidates(self.reader, self.profile, slab, buf)
        if len(cands) == 1:
            self._set_locked(cands[0], via_fallback=True)
            return
        if cands:
            tail = f"DefenceSystem fallback also has {len(cands)} candidates"
        else:
            tail = f"no valid DefenceSystem candidate in slab 0x{slab:X}"
        if fuel_problem:
            self._note_problem(f"{fuel_problem}; {tail}")
        else:
            self._note_problem(f"{tail}; need a FuelManager/status match to pick the player")

    def _set_locked(self, cand: DefenceCandidate, *, via_fallback: bool) -> None:
        self._def_slot = (cand.slab, cand.offset)
        self.entity = cand.entity
        self.lock_generation += 1
        self._invalid_since = 0.0
        self._lock_problem = ""
        self._lock_problem_logged = ""
        self._lock_problem_at = 0.0
        self._last_fuel_check = time.monotonic()
        target = "provisional ship" if via_fallback else "player ship"
        msg = (f"Locked onto {target}: entity=0x{cand.entity:X}, "
               f"DefenceSystem slot=0x{cand.slot:X}, shields={cand.view.shield_ratio * 100:.1f}%")
        if via_fallback:
            msg += " (sole DefenceSystem candidate; no FuelManager match)"
        self._log_info(msg)

    def _clear_lock(self) -> None:
        self._def_slot = None
        self._fuel_slot = None
        self.cached_fuel = None
        self._invalid_since = 0.0
        self._next_lock_at = 0.0

    def _invalidate(self, reason: str) -> None:
        was_locked = self._def_slot is not None
        self._clear_lock()
        if was_locked:
            self._log_info(f"Lost lock ({reason}); searching...")

    def request_relock(self, reason: str) -> None:
        """Force a fresh player-ship lock (e.g. after a journal Loadout/ShipyardSwap event)."""
        was_locked = self._def_slot is not None
        self._clear_lock()
        if was_locked:
            self._log_info(f"Relocking ({reason})...")

    # -- polling -------------------------------------------------------------
    def _try_read_locked(self, now: float) -> ShieldSample | None:
        if self._def_slot is None:
            return None
        slab, off = self._def_slot
        try:
            buf = self.reader.read(slab + off, DEF_SLOT_SIZE)
        except MemoryReadError:
            self._invalidate("DefenceSystem read failed")
            return None
        mb = self.reader.module_base
        spec = self.profile.defence
        if (len(buf) < DEF_SLOT_SIZE or _u64(buf, 0) != mb + spec.vtable_rva
                or _u64(buf, COMP_ENTITY_OFFSET) != self.entity):
            self._invalidate("DefenceSystem vtable/entity validation failed")
            return None
        dv = parse_defence(buf)
        if dv is None or dv.shield_ratio is None:
            if self._invalid_since == 0.0:
                self._invalid_since = now
            elif now - self._invalid_since >= 2.0:
                self._invalidate("shield ratio invalid for 2 seconds")
            return None
        self._invalid_since = 0.0
        return ShieldSample(
            ratio=dv.shield_ratio,
            hull_ratio=dv.hull_ratio,
            shield_max_mj=dv.shield_max_mj,
            hull_max=dv.hull_max,
            entity=self.entity,
            slot_addr=slab + off,
            timestamp=time.time(),
        )

    def _maybe_validate_fuel(self, fallback_hint: tuple[float, float] | None) -> None:
        self._refresh_live_status()
        hint = self._current_hint(fallback_hint)
        if self._fuel_slot is None:
            # A sole DefenceSystem slot is a provisional lock. As soon as the
            # fuel identity is available, either promote it or stop reporting it.
            fuel_res, problem, allow_fallback = self._resolve_fuel(hint)
            if fuel_res is not None:
                slab, cand = fuel_res
                if cand.entity != self.entity:
                    self._invalidate("provisional DefenceSystem lock differs from player fuel match")
                else:
                    self._fuel_slot = (slab, cand.offset)
                    self.cached_fuel = cand.view
            elif not allow_fallback:
                self._invalidate(problem)
            else:
                found = self._scan_defence_slab()
                cands = scan_defence_candidates(self.reader, self.profile, *found) if found else []
                if (len(cands) != 1 or cands[0].entity != self.entity
                        or (cands[0].slab, cands[0].offset) != self._def_slot):
                    self._invalidate("provisional DefenceSystem candidate is no longer unique")
            return
        slab, off = self._fuel_slot
        try:
            raw = self.reader.read(slab + off, FUEL_SLOT_SIZE)
        except MemoryReadError:
            self._invalidate("FuelManager read failed")
            return
        mb = self.reader.module_base
        spec = self.profile.fuel
        if (len(raw) < FUEL_SLOT_SIZE or _u64(raw, 0) != mb + spec.vtable_rva
                or _u64(raw, COMP_ENTITY_OFFSET) != self.entity):
            self._invalidate("FuelManager slot changed (ship switched?)")
            return
        fv = parse_fuel(raw)
        if fv is None:
            self._invalidate("FuelManager fields became invalid")
            return
        if not fuel_matches_player(fv, hint):
            shown = f"{hint[0]:.2f}" if hint is not None else "?"
            self._invalidate(
                f"FuelManager no longer matches player fuel "
                f"(slot main={fv.main_current:.2f}, status main={shown})"
            )
            return
        self.cached_fuel = fv

    def poll(self, fallback_hint: tuple[float, float] | None = None) -> ShieldSample | None:
        """Return a fresh shield sample, or None while searching / transiently unreadable."""
        now = time.monotonic()
        sample = self._try_read_locked(now)
        if sample is not None:
            if now - self._last_fuel_check >= self.fuel_check_interval_s:
                self._last_fuel_check = now
                self._maybe_validate_fuel(fallback_hint)
                if self._def_slot is None:
                    return None
            return sample
        if self._def_slot is not None:
            return None  # still locked; ratio is transiently invalid
        if now < self._next_lock_at:
            return None
        self._next_lock_at = now + self.RELOCK_INTERVAL_S
        self._lock(fallback_hint)
        return self._try_read_locked(now)


# ---------------------------------------------------------------------------
# Shield threshold state machine
# ---------------------------------------------------------------------------


def fmt_pct(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _compact_thresholds(values: list[float]) -> str:
    """Format descending thresholds, collapsing runs of consecutive integers."""
    if not values:
        return "(none)"

    def is_int(v: float) -> bool:
        return abs(v - round(v)) < 1e-9

    out: list[str] = []
    i = 0
    n = len(values)
    while i < n:
        j = i
        while (j + 1 < n and is_int(values[j]) and is_int(values[j + 1])
               and abs(values[j] - values[j + 1] - 1.0) < 1e-9):
            j += 1
        if j - i >= 2:
            out.append(f"{fmt_pct(values[i])}-{fmt_pct(values[j])}")
        else:
            out.extend(fmt_pct(v) for v in values[i:j + 1])
        i = j + 1
    return ", ".join(out)


RECOVERY_TOP_EPSILON = 0.05  # percent; 99.95% and above counts as reaching 100%


class ThresholdState:
    """Turns a stream of shield ratios into warning and recovery announcements.

    Downward (warnings):
    - Announces a threshold once when shields fall to or below it (after
      ``confirm_samples`` consecutive polls below it, to reject single-poll noise).
    - Re-arms a threshold only after shields recover above ``threshold + rearm_band``
      percentage points (hysteresis, so hovering at a threshold does not repeat).
    - Baseline is silent: starting the tool mid-fight will not replay thresholds
      that are already below the current value.
    - If one hit crosses several thresholds at once, only the lowest (most
      relevant to the current shield level) is announced.

    Upward (recovery):
    - ``recovery_thresholds`` fire when shields rise to or above the threshold
      (after ``confirm_samples`` polls), e.g. "Shields restored to 50 percent".
    - A recovery threshold re-arms only once shields fall below
      ``threshold - rearm_band`` again, so bouncing around a level does not
      repeat the callout.
    - If one regen burst crosses several recovery thresholds, only the highest
      is announced.

    Phrases come from ``phrases[threshold]`` when present, otherwise
    ``phrase.format(pct=...)``; same for ``recovery_phrases`` / ``recovery_phrase``.

    Hull alerts (``hull_thresholds``, off unless configured) are a separate
    downward-only stream fed by :meth:`update_hull`: same confirmation,
    lowest-crossed-on-a-burst rule and ``rearm_band`` hysteresis (re-armed
    once hull is repaired above ``threshold + rearm_band``). Phrases come from
    ``hull_phrases[threshold]`` / ``hull_phrase``. Hull and shields keep
    independent armed state, so a shield hit never consumes a hull alert and
    vice versa.
    """

    def __init__(self, thresholds: tuple[float, ...] = (90.0, 80.0, 70.0, 60.0, 50.0,
                                                       40.0, 30.0, 20.0, 10.0), *,
                 rearm_band: float = 2.0, confirm_samples: int = 2,
                 phrase: str = "Shields are at {pct} percent",
                 phrases: dict[float, str] | None = None,
                 recovery_thresholds: tuple[float, ...] = (),
                 recovery_phrase: str = "Shields restored to {pct} percent",
                 recovery_phrases: dict[float, str] | None = None,
                 announce_down: bool = False, down_phrase: str = "Shields down",
                 down_epsilon: float = 0.5,
                 hull_thresholds: tuple[float, ...] = (),
                 hull_phrase: str = "Hull is at {pct} percent",
                 hull_phrases: dict[float, str] | None = None):
        if not thresholds:
            raise ValueError("at least one threshold is required")
        self.thresholds = tuple(sorted({round(float(t), 2) for t in thresholds}, reverse=True))
        self.rearm_band = float(rearm_band)
        self.confirm_samples = max(1, int(confirm_samples))
        self.phrase = phrase
        self.phrases: dict[float, str] = {
            round(float(k), 2): str(v) for k, v in (phrases or {}).items()
        }
        self.recovery_thresholds = tuple(sorted(
            {round(float(t), 2) for t in recovery_thresholds}, reverse=True
        ))
        self.recovery_phrase = recovery_phrase
        self.recovery_phrases: dict[float, str] = {
            round(float(k), 2): str(v) for k, v in (recovery_phrases or {}).items()
        }
        self.announce_down = bool(announce_down)
        self.down_phrase = down_phrase
        self.down_epsilon = float(down_epsilon)
        self.hull_thresholds = tuple(sorted(
            {round(float(t), 2) for t in hull_thresholds}, reverse=True
        ))
        self.hull_phrase = hull_phrase
        self.hull_phrases: dict[float, str] = {
            round(float(k), 2): str(v) for k, v in (hull_phrases or {}).items()
        }
        self.armed: dict[float, bool] = {}
        self.pending: dict[float, int] = {}
        self.rearm_pending: dict[float, int] = {}
        self.rec_armed: dict[float, bool] = {}
        self.rec_pending: dict[float, int] = {}
        self.rec_rearm_pending: dict[float, int] = {}
        self.armed_down = False
        self.pending_down = 0
        self.rearm_down_pending = 0
        self.hull_armed: dict[float, bool] = {}
        self.hull_pending: dict[float, int] = {}
        self.hull_rearm_pending: dict[float, int] = {}
        self.hull_baselined = False
        self.baselined = False
        self.reset()

    def reset(self) -> None:
        self.armed = {t: False for t in self.thresholds}
        self.pending = {t: 0 for t in self.thresholds}
        self.rearm_pending = {t: 0 for t in self.thresholds}
        self.rec_armed = {r: False for r in self.recovery_thresholds}
        self.rec_pending = {r: 0 for r in self.recovery_thresholds}
        self.rec_rearm_pending = {r: 0 for r in self.recovery_thresholds}
        self.armed_down = False
        self.pending_down = 0
        self.rearm_down_pending = 0
        self.hull_armed = {t: False for t in self.hull_thresholds}
        self.hull_pending = {t: 0 for t in self.hull_thresholds}
        self.hull_rearm_pending = {t: 0 for t in self.hull_thresholds}
        self.hull_baselined = False
        self.baselined = False

    def clear_pending(self) -> None:
        """Drop in-progress confirmations without changing armed/baseline state."""
        self.pending = {t: 0 for t in self.thresholds}
        self.rearm_pending = {t: 0 for t in self.thresholds}
        self.rec_pending = {r: 0 for r in self.recovery_thresholds}
        self.rec_rearm_pending = {r: 0 for r in self.recovery_thresholds}
        self.pending_down = 0
        self.rearm_down_pending = 0
        self._clear_hull_pending()

    def _clear_hull_pending(self) -> None:
        self.hull_pending = {t: 0 for t in self.hull_thresholds}
        self.hull_rearm_pending = {t: 0 for t in self.hull_thresholds}

    # -- phrase lookup --------------------------------------------------------
    def phrase_for(self, threshold: float) -> str:
        t = round(float(threshold), 2)
        text = self.phrases.get(t)
        if text is None:
            text = self.phrase
        return text.format(pct=fmt_pct(t))

    def recovery_phrase_for(self, threshold: float) -> str:
        r = round(float(threshold), 2)
        text = self.recovery_phrases.get(r)
        if text is None:
            text = self.recovery_phrase
        return text.format(pct=fmt_pct(r))

    def hull_phrase_for(self, threshold: float) -> str:
        t = round(float(threshold), 2)
        text = self.hull_phrases.get(t)
        if text is None:
            text = self.hull_phrase
        return text.format(pct=fmt_pct(t))

    def all_phrases(self) -> list[str]:
        """Every static phrase this state can announce (for pre-rendering)."""
        out: list[str] = []
        seen: set[str] = set()
        for t in self.thresholds:
            p = self.phrase_for(t)
            if p not in seen:
                seen.add(p)
                out.append(p)
        for t in self.hull_thresholds:
            p = self.hull_phrase_for(t)
            if p not in seen:
                seen.add(p)
                out.append(p)
        # ascending: recovery 25% is the most likely to be needed first after a drop
        for r in sorted(self.recovery_thresholds):
            p = self.recovery_phrase_for(r)
            if p not in seen:
                seen.add(p)
                out.append(p)
        if self.announce_down and self.down_phrase not in seen:
            out.append(self.down_phrase)
        return out

    def baseline(self, ratio: float, hull_ratio: float | None = None) -> None:
        """Set initial state from the current ratios without announcing anything."""
        pct = max(0.0, min(100.0, ratio * 100.0))
        for t in self.thresholds:
            self.armed[t] = pct > t
            self.pending[t] = 0
            self.rearm_pending[t] = 0
        for r in self.recovery_thresholds:
            self.rec_armed[r] = pct < r - self.rearm_band
            self.rec_pending[r] = 0
            self.rec_rearm_pending[r] = 0
        self.armed_down = pct > self.down_epsilon
        self.pending_down = 0
        self.rearm_down_pending = 0
        self.baseline_hull(hull_ratio)
        self.baselined = True

    def baseline_hull(self, hull_ratio: float | None) -> None:
        """Silently set the hull armed state (``None`` leaves it un-baselined)."""
        if hull_ratio is None:
            self.hull_armed = {t: False for t in self.hull_thresholds}
            self.hull_pending = {t: 0 for t in self.hull_thresholds}
            self.hull_rearm_pending = {t: 0 for t in self.hull_thresholds}
            self.hull_baselined = False
            return
        hpct = max(0.0, min(100.0, hull_ratio * 100.0))
        for t in self.hull_thresholds:
            self.hull_armed[t] = hpct > t
            self.hull_pending[t] = 0
            self.hull_rearm_pending[t] = 0
        self.hull_baselined = True

    def armed_list(self) -> list[float]:
        return [t for t in self.thresholds if self.armed.get(t)]

    def recovery_armed_list(self) -> list[float]:
        return [r for r in self.recovery_thresholds if self.rec_armed.get(r)]

    def hull_armed_list(self) -> list[float]:
        return [t for t in self.hull_thresholds if self.hull_armed.get(t)]

    def armed_text(self) -> str:
        return _compact_thresholds(self.armed_list())

    def recovery_armed_text(self) -> str:
        return _compact_thresholds(self.recovery_armed_list())

    def hull_armed_text(self) -> str:
        return _compact_thresholds(self.hull_armed_list())

    @staticmethod
    def _recovery_reached(pct: float, r: float) -> bool:
        if r >= 100.0:
            return pct >= 100.0 - RECOVERY_TOP_EPSILON
        return pct >= r

    def _shield_category(self, threshold: float) -> str:
        """Classify a shield threshold using configured metadata (never phrase text)."""
        if threshold <= 0.005:
            return ANNOUNCE_CRITICAL_OFFLINE
        if round(float(threshold), 2) in self.phrases:
            return ANNOUNCE_SHIELD_WARNING
        if threshold <= 10.0:
            return ANNOUNCE_SHIELD_COUNTDOWN
        return ANNOUNCE_SHIELD_WARNING

    @staticmethod
    def _hull_category(threshold: float) -> str:
        return ANNOUNCE_CRITICAL_HULL if threshold <= 50.0 else ANNOUNCE_HULL_WARNING

    def update(self, ratio: float) -> list[str]:
        """Feed one shield ratio (0..1). Returns announcement phrases to speak."""
        return [a.text for a in self.update_announcements(ratio)]

    def update_announcements(self, ratio: float) -> list[Announcement]:
        """Like :meth:`update`, but each phrase carries its structured category."""
        if not self.baselined:
            self.baseline(ratio)
            return []
        pct = max(0.0, min(100.0, ratio * 100.0))
        crossed: list[float] = []
        for t in self.thresholds:
            if pct > t + self.rearm_band:
                self.pending[t] = 0
                if self.armed[t]:
                    self.rearm_pending[t] = 0
                else:
                    # Re-arming needs the same consecutive-sample confirmation as
                    # crossing down, so one noisy spike cannot re-arm a warning.
                    self.rearm_pending[t] += 1
                    if self.rearm_pending[t] >= self.confirm_samples:
                        self.armed[t] = True
                        self.rearm_pending[t] = 0
            elif self.armed[t] and pct <= t:
                self.rearm_pending[t] = 0
                self.pending[t] += 1
                if self.pending[t] >= self.confirm_samples:
                    crossed.append(t)
                    self.armed[t] = False
                    self.pending[t] = 0
            else:
                self.pending[t] = 0
                self.rearm_pending[t] = 0
        spoken: list[Announcement] = []
        if crossed:
            lowest = min(crossed)
            spoken.append(Announcement(self.phrase_for(lowest), self._shield_category(lowest)))

        rec_crossed: list[float] = []
        for r in self.recovery_thresholds:
            if pct < r - self.rearm_band:
                self.rec_pending[r] = 0
                if self.rec_armed[r]:
                    self.rec_rearm_pending[r] = 0
                else:
                    self.rec_rearm_pending[r] += 1
                    if self.rec_rearm_pending[r] >= self.confirm_samples:
                        self.rec_armed[r] = True
                        self.rec_rearm_pending[r] = 0
            elif self.rec_armed[r] and self._recovery_reached(pct, r):
                self.rec_rearm_pending[r] = 0
                self.rec_pending[r] += 1
                if self.rec_pending[r] >= self.confirm_samples:
                    rec_crossed.append(r)
                    self.rec_armed[r] = False
                    self.rec_pending[r] = 0
            else:
                self.rec_pending[r] = 0
                self.rec_rearm_pending[r] = 0
        if rec_crossed:
            highest = max(rec_crossed)
            spoken.append(Announcement(self.recovery_phrase_for(highest), ANNOUNCE_SHIELD_RECOVERY))

        if self.announce_down:
            if pct <= self.down_epsilon:
                self.rearm_down_pending = 0
                if self.armed_down:
                    self.pending_down += 1
                    if self.pending_down >= self.confirm_samples:
                        spoken.append(Announcement(self.down_phrase, ANNOUNCE_CRITICAL_OFFLINE))
                        self.armed_down = False
                        self.pending_down = 0
                else:
                    self.pending_down = 0
            else:
                self.pending_down = 0
                if pct > self.down_epsilon + max(self.rearm_band, 1.0):
                    if self.armed_down:
                        self.rearm_down_pending = 0
                    else:
                        self.rearm_down_pending += 1
                        if self.rearm_down_pending >= self.confirm_samples:
                            self.armed_down = True
                            self.rearm_down_pending = 0
                else:
                    self.rearm_down_pending = 0
        return spoken

    def update_hull(self, ratio: float | None) -> list[str]:
        """Feed one hull ratio (0..1). Returns hull warning phrases to speak.

        ``None`` (hull unreadable on this poll) breaks pending confirmations.
        The first valid hull value seen while un-baselined sets the baseline silently."""
        return [a.text for a in self.update_hull_announcements(ratio)]

    def update_hull_announcements(self, ratio: float | None) -> list[Announcement]:
        """Like :meth:`update_hull`, but each phrase carries its structured category."""
        if not self.hull_thresholds:
            return []
        if ratio is None:
            self._clear_hull_pending()
            return []
        if not self.hull_baselined:
            self.baseline_hull(ratio)
            return []
        pct = max(0.0, min(100.0, ratio * 100.0))
        crossed: list[float] = []
        for t in self.hull_thresholds:
            if pct > t + self.rearm_band:
                self.hull_pending[t] = 0
                if self.hull_armed[t]:
                    self.hull_rearm_pending[t] = 0
                else:
                    self.hull_rearm_pending[t] += 1
                    if self.hull_rearm_pending[t] >= self.confirm_samples:
                        self.hull_armed[t] = True
                        self.hull_rearm_pending[t] = 0
            elif self.hull_armed[t] and pct <= t:
                self.hull_rearm_pending[t] = 0
                self.hull_pending[t] += 1
                if self.hull_pending[t] >= self.confirm_samples:
                    crossed.append(t)
                    self.hull_armed[t] = False
                    self.hull_pending[t] = 0
            else:
                self.hull_pending[t] = 0
                self.hull_rearm_pending[t] = 0
        if not crossed:
            return []
        lowest = min(crossed)
        return [Announcement(self.hull_phrase_for(lowest), self._hull_category(lowest))]


# ---------------------------------------------------------------------------
# Console / logging
# ---------------------------------------------------------------------------


def _message_box(text: str, title: str = APP_NAME, *, error: bool = True) -> None:
    """Show a native message box (used when there is no console, e.g. pythonw.exe)."""
    if os.name != "nt":
        return
    try:
        flags = 0x10 if error else 0x40
        ctypes.windll.user32.MessageBoxW(None, str(text), str(title), flags)
    except Exception:
        pass


def _is_windowless() -> bool:
    """True when running without a console (pythonw.exe: stdout/stderr are None)."""
    return os.name == "nt" and (sys.stdout is None or sys.stderr is None)


class Console:
    MAX_LOG_BYTES = 2 * 1024 * 1024

    def __init__(self, *, verbose: bool = False, quiet: bool = False,
                 log_path: str | Path | None = None):
        self.verbose = verbose
        self.quiet = quiet
        self._lock = threading.Lock()
        self._fp = None
        self._has_console = sys.stdout is not None
        if log_path:
            try:
                path = Path(log_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if path.stat().st_size > self.MAX_LOG_BYTES:
                        old = path.with_name(path.name + ".old")
                        try:
                            os.replace(path, old)
                        except OSError:
                            pass
                except OSError:
                    pass
                self._fp = open(path, "a", encoding="utf-8", buffering=1)
            except OSError as exc:
                if self._has_console:
                    print(f"[warn] could not open log file {log_path}: {exc}", flush=True)

    @staticmethod
    def _stamp() -> str:
        return time.strftime("%H:%M:%S")

    def _write(self, text: str, *, show: bool = True, to_file: bool = True) -> None:
        with self._lock:
            if show and self._has_console:
                try:
                    print(text, flush=True)
                except (OSError, ValueError):
                    pass
            if to_file and self._fp is not None:
                try:
                    self._fp.write(text + "\n")
                except OSError:
                    pass

    def info(self, msg: str) -> None:
        self._write(f"[{self._stamp()}] {msg}", show=not self.quiet)

    def debug(self, msg: str) -> None:
        if self.verbose:
            self._write(f"[{self._stamp()}] (debug) {msg}", show=not self.quiet)

    def warn(self, msg: str) -> None:
        self._write(f"[{self._stamp()}] WARNING: {msg}", show=not self.quiet)

    def error(self, msg: str) -> None:
        self._write(f"[{self._stamp()}] ERROR: {msg}", show=True)

    def announce(self, text: str, ratio: float, extra: str = "",
                 label: str = "shields") -> None:
        suffix = f"  [{extra}]" if extra else ""
        self._write(f"[{self._stamp()}] >>> {text}   ({label} {ratio * 100:.1f}%){suffix}", show=True)

    def raw(self, text: str) -> None:
        self._write(text, show=True)

    def close(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.close()
                except OSError:
                    pass
                self._fp = None


# ---------------------------------------------------------------------------
# Optional legacy Windows SAPI text-to-speech via a persistent PowerShell worker
# ---------------------------------------------------------------------------

_PS_WORKER_BODY = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$want = '__VOICE__'
if ($want.Length -gt 0) {
  $m = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Name -like ('*' + $want + '*') } | Select-Object -First 1
  if ($m) { $s.SelectVoice($m.VoiceInfo.Name) }
}
$s.Rate = __RATE__
$s.Volume = __VOLUME__
[Console]::Out.WriteLine('READY')
[Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($null -eq $line) { break }
  if ($line -eq '__QUIT__') { break }
  if ($line.Length -eq 0) { [Console]::Out.WriteLine('DONE'); [Console]::Out.Flush(); continue }
  try { $s.Speak($line) } catch { }
  [Console]::Out.WriteLine('DONE')
  [Console]::Out.Flush()
}
"""


def _powershell_exe() -> str:
    system_ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if system_ps.exists():
        return str(system_ps)
    found = shutil.which("powershell.exe") or shutil.which("powershell")
    if not found:
        raise RuntimeError("Windows PowerShell (powershell.exe) not found; cannot run SAPI speech")
    return found


def _encode_ps(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


class SapiTts:
    """Speaks text through Windows SAPI (System.Speech) using a long-lived worker."""

    def __init__(self, voice: str = "", rate: int = 0, volume: int = 100, *,
                 log: Any = None, drop_stale: bool = True):
        self.voice = str(voice or "")
        self.rate = _clamp_int(rate, -10, 10, 0)
        self.volume = _clamp_int(volume, 0, 100, 100)
        self.drop_stale = bool(drop_stale)
        self._log = log or (lambda _msg: None)
        self._io_lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._reader_thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._done = threading.Event()
        self._cv = threading.Condition()
        self._pending: list[_PendingSpeech] = []
        self._announce_seq = 0
        self._active_speech: _SpeechTurn | None = None
        self._worker: threading.Thread | None = None
        self._closed = False
        self._closing = threading.Event()
        self._io_abort = threading.Event()
        self._fallback_warned = False

    # -- worker process ------------------------------------------------------
    def _worker_script(self) -> str:
        return (_PS_WORKER_BODY
                .replace("__VOICE__", self.voice.replace("'", "''"))
                .replace("__RATE__", str(self.rate))
                .replace("__VOLUME__", str(self.volume)))

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.strip()
                if line == "READY":
                    self._ready.set()
                elif line == "DONE":
                    self._done.set()
                elif line and not line.startswith(("#< CLIXML", "<Objs ", "<?xml")):
                    self._log(f"TTS worker: {line}")
        except (OSError, ValueError):
            pass
        finally:
            self._ready.set()  # unblock waiters if the worker died during startup

    def _spawn_locked(self) -> bool:
        if self._closed or self._closing.is_set():
            return False
        exe = _powershell_exe()
        script = self._worker_script()
        self._ready.clear()
        self._done.clear()
        proc = subprocess.Popen(
            [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", _encode_ps(script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        self._proc = proc
        self._reader_thread = threading.Thread(target=self._reader, args=(proc,),
                                               name="tts-reader", daemon=True)
        self._reader_thread.start()
        deadline = time.monotonic() + 10.0
        while not self._ready.wait(timeout=0.05):
            if self._closing.is_set() or self._closed:
                break
            if proc.poll() is not None:
                break
            if time.monotonic() >= deadline:
                break
        if (not self._ready.is_set() or proc.poll() is not None
                or self._closing.is_set() or self._closed):
            self._kill_locked()
            return False
        return True

    def _ensure_proc_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._kill_locked()
        return self._spawn_locked()

    def _kill_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    if proc.stdin:
                        proc.stdin.write("__QUIT__\n")
                        proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            for stream in (proc.stdin, proc.stdout):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass

    # -- synchronous speech ---------------------------------------------------
    def _speak_sync(self, text: str, *, turn: _SpeechTurn | None = None) -> bool:
        clean = " ".join(str(text).split())
        if not clean:
            return True
        with self._io_lock:
            if self._io_abort.is_set():
                return False
            if not self._ensure_proc_locked():
                return False
            proc = self._proc
            assert proc is not None and proc.stdin is not None
            self._done.clear()
            if not _begin_speech(self._cv, self._io_abort, turn):
                return False
            try:
                proc.stdin.write(clean + "\n")
                proc.stdin.flush()
            except OSError:
                self._kill_locked()
                return False
            timeout = 8.0 + 0.12 * len(clean)
            deadline = time.monotonic() + timeout
            while not self._done.wait(timeout=0.05):
                if self._io_abort.is_set():
                    return False
                if time.monotonic() >= deadline:
                    self._log("TTS worker timed out mid-sentence; restarting it")
                    self._kill_locked()
                    return False
            return not self._io_abort.is_set()

    def _speak_oneshot(self, text: str, *, turn: _SpeechTurn | None = None) -> bool:
        clean = " ".join(str(text).split())
        if not clean:
            return True
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$want = {_ps_quote(self.voice)}; "
            "if ($want.Length -gt 0) { $m = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Name -like ('*' + $want + '*') } | Select-Object -First 1; if ($m) { $s.SelectVoice($m.VoiceInfo.Name) } }; "
            f"$s.Rate = {self.rate}; $s.Volume = {self.volume}; "
            f"$s.Speak({_ps_quote(clean)})"
        )
        if not _begin_speech(self._cv, self._io_abort, turn):
            return False
        try:
            cp = subprocess.run(
                [_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", _encode_ps(script)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=25, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            return cp.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    # -- public API ------------------------------------------------------------
    def prewarm(self) -> bool:
        with self._io_lock:
            if self._closed or self._closing.is_set():
                return False
            return self._ensure_proc_locked()

    def speak_sync(self, text: str) -> bool:
        """Blocking speak (used by --test-tts and --simulate --speak)."""
        if self._speak_sync(text):
            return True
        if self._closed or self._closing.is_set() or self._io_abort.is_set():
            return False
        if not self._fallback_warned:
            self._fallback_warned = True
            self._log("TTS worker unavailable; falling back to one-shot speech")
        return self._speak_oneshot(text)

    def _run_worker(self) -> None:
        while True:
            with self._cv:
                while not self._closed and not self._pending:
                    self._cv.wait(timeout=0.25)
                if not self._pending:
                    if self._closed:
                        return
                    continue
                item = self._pending.pop(0)
                self._active_speech = turn = _SpeechTurn(item.category)
            try:
                if not self._speak_sync(item.text, turn=turn):
                    with self._cv:
                        if turn.cancelled or self._closing.is_set():
                            continue
                    if not self._fallback_warned:
                        self._fallback_warned = True
                        self._log("TTS worker unavailable; falling back to one-shot speech")
                    self._speak_oneshot(item.text, turn=turn)
            finally:
                with self._cv:
                    self._active_speech = None
                    self._cv.notify_all()

    def speak(self, text: str, category: str = ANNOUNCE_MANUAL) -> None:
        """Queue an announcement for asynchronous speech (never blocks caller).

        Uses the same structured priority queue as the neural engines."""
        clean = " ".join(str(text).split())
        if not clean:
            return
        with self._cv:
            if self._closed:
                return
            self._announce_seq += 1
            _queue_announcement(self._pending, clean, category,
                                drop_stale=self.drop_stale, seq=self._announce_seq)
            self._cv.notify_all()
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run_worker, name="tts-worker",
                                                daemon=True)
                self._worker.start()

    def wait_drained(self, timeout: float = 15.0) -> bool:
        end = time.monotonic() + timeout
        with self._cv:
            while self._pending or self._active_speech is not None:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                self._cv.wait(timeout=remaining)
            return True

    def has_pending_speech(self) -> bool:
        with self._cv:
            return bool(self._pending) or self._active_speech is not None

    def discard_pending_combat(self) -> int:
        with self._cv:
            dropped = _discard_combat(self._pending, self._active_speech)
            self._cv.notify_all()
            return dropped

    def close(self, drain: bool = True, timeout: float = 15.0) -> None:
        self._closing.set()
        with self._cv:
            if self._closed:
                return
        if drain:
            self.wait_drained(timeout=timeout)
        # After draining (or immediately for a forced close), stop any stalled
        # synthesis so close does not wait on the worker's speech timeout.
        self._io_abort.set()
        with self._cv:
            if self._closed:
                return
            self._closed = True
            if not drain:
                self._pending.clear()
            self._cv.notify_all()
            worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)
        with self._io_lock:
            self._kill_locked()


def list_sapi_voices() -> list[str]:
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { $i = $_.VoiceInfo; "
        "'{0} | {1} | {2} | enabled={3}' -f $i.Name, $i.Gender, $i.Culture, $_.Enabled }"
    )
    cp = subprocess.run(
        [_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", _encode_ps(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if cp.returncode != 0:
        raise RuntimeError((cp.stderr or cp.stdout or "PowerShell voice query failed").strip())
    return [line.strip() for line in cp.stdout.splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# Open-source neural TTS: Kokoro-82M (kokoro-onnx) by default, Piper optional
# (both live in tts/pylibs + ONNX models under tts/)
# ---------------------------------------------------------------------------

PIPER_VOICE_DIRNAME = "voices"
PIPER_PYLIBS_DIRNAME = "pylibs"
PIPER_WORKER_NAME = "piper_worker.py"
KOKORO_DIRNAME = "kokoro"
KOKORO_MODEL_NAME = "kokoro-v1.0.onnx"
KOKORO_VOICES_NAME = "voices-v1.0.bin"
KOKORO_WORKER_NAME = "kokoro_worker.py"


def piper_rate_to_length_scale(rate: int) -> float:
    """Map a SAPI-style rate (-10..10) to Piper's phoneme length scale.

    rate 0 -> 1.0 (voice default), rate +2 -> 0.9 (faster), rate -2 -> 1.1 (slower).
    """
    return round(max(0.5, min(1.5, 1.0 - 0.05 * float(rate))), 3)


def kokoro_rate_to_speed(rate: int) -> float:
    """Map a SAPI-style rate (-10..10) to Kokoro's speed multiplier.

    rate 0 -> 1.0, rate +2 -> 1.10 (faster), rate -2 -> 0.90 (slower).
    """
    return round(max(0.6, min(1.6, 1.0 + 0.05 * float(rate))), 3)


# Kokoro voice-name prefixes -> (language, gender, espeak-ng language code).
# The bundled voices-v1.0.bin uses these two-letter language + gender prefixes.
KOKORO_VOICE_GROUPS: dict[str, tuple[str, str, str]] = {
    "af": ("American English", "female", "en-us"),
    "am": ("American English", "male", "en-us"),
    "bf": ("British English", "female", "en-gb"),
    "bm": ("British English", "male", "en-gb"),
    "ef": ("Spanish", "female", "es"),
    "em": ("Spanish", "male", "es"),
    "ff": ("French", "female", "fr-fr"),
    "hf": ("Hindi", "female", "hi"),
    "hm": ("Hindi", "male", "hi"),
    "if": ("Italian", "female", "it"),
    "im": ("Italian", "male", "it"),
    "jf": ("Japanese", "female", "ja"),
    "jm": ("Japanese", "male", "ja"),
    "pf": ("Portuguese", "female", "pt-br"),
    "pm": ("Portuguese", "male", "pt-br"),
    "zf": ("Mandarin", "female", "cmn"),
    "zm": ("Mandarin", "male", "cmn"),
}


def kokoro_voice_group(voice: str) -> str:
    """Language + gender prefix of a Kokoro voice name (e.g. ``bf_emma`` -> ``bf``)."""
    return (voice or "").strip().lower().split("_", 1)[0]


def kokoro_lang_for_voice(voice: str) -> str:
    """Pick the G2P language from a Kokoro voice code (af_/am_ -> en-us, bf_/bm_ -> en-gb, ...)."""
    info = KOKORO_VOICE_GROUPS.get(kokoro_voice_group(voice))
    return info[2] if info else "en-us"


def kokoro_voice_nick(voice: str) -> str:
    """Short nickname for a Kokoro voice: ``bf_emma`` -> ``Emma``."""
    if "_" in voice:
        return voice.split("_", 1)[1].replace("_", " ").title()
    return voice


def kokoro_voice_label(voice: str) -> str:
    """Human label: ``bf_emma`` -> ``Emma (British English female)``."""
    info = KOKORO_VOICE_GROUPS.get(kokoro_voice_group(voice))
    nick = kokoro_voice_nick(voice)
    if info is None:
        return nick
    return f"{nick} ({info[0]} {info[1]})"


def resolve_voice_query(query: str, voices: list[str]) -> str:
    """Resolve an exact voice name or a unique suffix (``bella`` -> ``af_bella``)."""
    q = (query or "").strip().lower()
    if not q:
        raise ValueError("voice name is empty")
    lowered = {v.lower(): v for v in voices}
    if q in lowered:
        return lowered[q]
    suffix = sorted({v for v in voices if "_" in v and v.lower().split("_", 1)[1] == q})
    if len(suffix) == 1:
        return suffix[0]
    if suffix:
        raise ValueError(f"'{query}' is ambiguous: {', '.join(suffix)}")
    raise ValueError(f"unknown voice '{query}' (use --list-voices to see them)")


def resolve_voice_for_config(cfg: "AppConfig", query: str) -> tuple[str, str]:
    """Return (voice, engine) for a --voice override, switching engine if that's where the voice lives."""
    if cfg.tts_engine == "sapi":
        return query.strip(), "sapi"
    tts_dir = tts_dir_for_config(cfg)
    kokoro = list_kokoro_voices(tts_dir)
    piper = list_piper_voices(tts_dir)
    if cfg.tts_engine == "piper":
        try:
            return resolve_voice_query(query, piper), "piper"
        except ValueError:
            pass
        return resolve_voice_query(query, kokoro), "kokoro"
    try:
        return resolve_voice_query(query, kokoro), "kokoro"
    except ValueError:
        if piper:
            return resolve_voice_query(query, piper), "piper"
        raise


def tts_dir_for_config(cfg: "AppConfig") -> Path:
    base = Path(cfg.tts_dir).expanduser()
    if not base.is_absolute():
        base = SCRIPT_DIR / base
    return base


def piper_worker_path(tts_dir: Path) -> Path:
    candidate = tts_dir / PIPER_WORKER_NAME
    if candidate.is_file():
        return candidate
    return SCRIPT_DIR / "tts" / PIPER_WORKER_NAME


def kokoro_worker_path(tts_dir: Path) -> Path:
    candidate = tts_dir / KOKORO_WORKER_NAME
    if candidate.is_file():
        return candidate
    return SCRIPT_DIR / "tts" / KOKORO_WORKER_NAME


def list_piper_voices(tts_dir: Path) -> list[str]:
    voices_dir = tts_dir / PIPER_VOICE_DIRNAME
    try:
        return sorted(p.stem for p in voices_dir.glob("*.onnx") if p.is_file())
    except OSError:
        return []


def list_kokoro_voices(tts_dir: Path) -> list[str]:
    """List voices bundled in ``tts/kokoro/voices-v1.0.bin`` (a NumPy npz archive)."""
    voices_path = tts_dir / KOKORO_DIRNAME / KOKORO_VOICES_NAME
    if not voices_path.is_file():
        return []
    try:
        with zipfile.ZipFile(voices_path) as zf:
            return sorted(name[:-4] for name in zf.namelist() if name.endswith(".npy"))
    except (OSError, zipfile.BadZipFile):
        return []


_TEMP_NAME_LOCK = threading.Lock()
_TEMP_NAME_COUNTER = 0
_TEMP_PROCESS_NONCE = os.urandom(4).hex()
_CACHE_REPLACE_LOCK = threading.Lock()


def _unique_temp_tag() -> str:
    """Process-unique token for temporary WAV/staging files (engines/threads)."""
    global _TEMP_NAME_COUNTER
    with _TEMP_NAME_LOCK:
        _TEMP_NAME_COUNTER += 1
        seq = _TEMP_NAME_COUNTER
    return f"{os.getpid()}_{_TEMP_PROCESS_NONCE}_{seq}"


class PiperTts:
    """Speaks text with the open-source Piper neural TTS engine.

    A child Python process (``tts/piper_worker.py``) loads the ONNX voice once
    and keeps it resident; each announcement is synthesized to a temporary WAV
    and played through Windows ``winsound``. Announcements are handled on a
    background thread so the memory-polling loop never blocks.
    """

    _label = "Piper"

    def __init__(self, *, model_path: str | Path, pylibs_dir: str | Path,
                 worker_script: str | Path, rate: int = 0, volume: int = 100,
                 log: Any = None, python_exe: str | None = None,
                 startup_timeout_s: float = 45.0, drop_stale: bool = True,
                 cache_dir: str | Path | None = None):
        self.model_path = Path(model_path)
        self.config_path = Path(str(self.model_path) + ".json")
        self.pylibs_dir = Path(pylibs_dir)
        self.worker_script = Path(worker_script)
        self.length_scale = piper_rate_to_length_scale(rate)
        self.volume = max(0.0, min(1.0, float(volume) / 100.0))
        self.drop_stale = bool(drop_stale)
        self._log = log or (lambda _msg: None)
        self._python = python_exe or sys.executable
        self._startup_timeout_s = float(startup_timeout_s)
        self._io_lock = threading.RLock()
        self._play_lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._reader_thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._done = threading.Event()
        self._req_id = 0
        self._active_id = 0
        self._req_error: str | None = None
        self._startup_error: str | None = None
        self._last_noise = ""
        self._cv = threading.Condition()
        self._pending: list[_PendingSpeech] = []
        self._announce_seq = 0
        self._prerender: list[str] = []
        self._active_speech: _SpeechTurn | None = None
        self._prerender_active: str | None = None
        self._worker: threading.Thread | None = None
        self._prerender_worker: threading.Thread | None = None
        self._closed = False
        self._closing = threading.Event()
        self._io_abort = threading.Event()
        self._play_warned = False
        self._tmp_dir = Path(tempfile.gettempdir()) / "ed_shield_callout_tts"
        self._tmp_nonce = _unique_temp_tag()
        self._tmp_seq = 0
        try:
            self._tmp_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._cache_dir = (Path(cache_dir) if cache_dir is not None
                           else self.worker_script.parent / "cache")

    # -- worker process ------------------------------------------------------
    def _validate_assets(self) -> str | None:
        if not self.model_path.is_file():
            return f"Piper voice model not found: {self.model_path}"
        if not self.config_path.is_file():
            return f"Piper voice config not found: {self.config_path}"
        if not self.worker_script.is_file():
            return f"Piper worker script not found: {self.worker_script}"
        if not (self.pylibs_dir / "piper_tts").is_dir():
            return f"piper-tts is not installed in {self.pylibs_dir}"
        return None

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            for raw in proc.stdout:  # type: ignore[union-attr]
                line = raw.strip()
                if not line:
                    continue
                if line == "READY":
                    self._ready.set()
                elif line.startswith("DONE "):
                    try:
                        done_id = int(line[5:].strip())
                    except ValueError:
                        done_id = -1
                    if done_id == self._active_id:
                        self._done.set()
                elif line.startswith("ERR "):
                    parts = line.split(" ", 2)
                    try:
                        err_id = int(parts[1])
                    except (IndexError, ValueError):
                        err_id = -1
                    if err_id == self._active_id:
                        self._req_error = parts[2] if len(parts) > 2 else "synthesis error"
                        self._done.set()
                elif line.startswith("FAIL "):
                    self._startup_error = line[5:].strip() or "worker failed to start"
                    self._ready.set()
                else:
                    self._last_noise = line
        except (OSError, ValueError):
            pass
        finally:
            self._ready.set()  # unblock waiters if the worker died during startup
            self._done.set()   # unblock a pending request if the worker died

    def _worker_args(self) -> list[str]:
        return [
            "--model", str(self.model_path),
            "--config", str(self.config_path),
            "--pylibs", str(self.pylibs_dir),
            "--length-scale", str(self.length_scale),
            "--volume", f"{self.volume:.3f}",
        ]

    def _spawn_locked(self) -> bool:
        self._startup_error = None
        if self._closed or self._closing.is_set():
            self._startup_error = "cancelled"
            return False
        self._ready.clear()
        self._done.clear()
        problem = self._validate_assets()
        if problem:
            self._startup_error = problem
            self._log(f"{self._label} TTS: {problem}")
            return False
        cmd = [self._python, "-u", str(self.worker_script), *self._worker_args()]
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env.pop("PYTHONPATH", None)
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1, env=env,
                cwd=str(self.worker_script.parent),
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            self._startup_error = f"could not start {self._label} worker: {exc}"
            self._log(f"{self._label} TTS: {self._startup_error}")
            return False
        self._proc = proc
        self._reader_thread = threading.Thread(target=self._reader, args=(proc,),
                                               name=f"{self._label.lower()}-reader", daemon=True)
        self._reader_thread.start()
        deadline = time.monotonic() + self._startup_timeout_s
        cancelled = False
        # Wait in short slices and wake on close() so cancelling a voice switch
        # never has to sit out the full (up to 90 s) model-load timeout.
        while not self._ready.wait(timeout=0.05):
            if self._closing.is_set() or self._closed:
                cancelled = True
                break
            if proc.poll() is not None:
                break
            if time.monotonic() >= deadline:
                self._startup_error = (f"{self._label} worker did not become ready within "
                                       f"{self._startup_timeout_s:.0f}s")
                break
        if not cancelled and (self._closing.is_set() or self._closed):
            cancelled = True
        if cancelled:
            self._startup_error = "cancelled"
            self._kill_locked()
            return False
        if self._startup_error or proc.poll() is not None or not self._ready.is_set():
            if self._startup_error is None:
                self._startup_error = f"{self._label} worker exited during startup"
            self._log(f"{self._label} TTS: {self._startup_error}")
            self._kill_locked()
            return False
        return True

    def _ensure_proc_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._kill_locked()
        return self._spawn_locked()

    def _kill_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    if proc.stdin:
                        proc.stdin.write("__QUIT__\n")
                        proc.stdin.flush()
                except (OSError, ValueError):
                    pass
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            for stream in (proc.stdin, proc.stdout):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass

    def _request_payload(self, req_id: int, text: str, out_path: Path) -> str:
        """JSON line sent to the worker for one synthesis request."""
        return json.dumps({"id": req_id, "text": text, "out": str(out_path)})

    # -- synthesis + playback -------------------------------------------------
    def _next_wav_path(self) -> Path:
        with self._cv:
            self._tmp_seq += 1
            seq = self._tmp_seq
        # Unique per engine (and process) so two engines rendering in the same
        # process can never overwrite or clean up each other's temporary WAV.
        return self._tmp_dir / f"say_{self._tmp_nonce}_{seq}.wav"

    def _synthesize(self, text: str, out_path: Path) -> bool:
        with self._io_lock:
            if self._io_abort.is_set():
                return False
            if not self._ensure_proc_locked():
                return False
            proc = self._proc
            if proc is None or proc.stdin is None:
                return False
            self._req_id += 1
            req_id = self._req_id
            self._active_id = req_id
            self._req_error = None
            self._done.clear()
            payload = self._request_payload(req_id, text, out_path)
            try:
                proc.stdin.write(payload + "\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                self._kill_locked()
                return False
            timeout = 25.0 + 0.15 * len(text)
            deadline = time.monotonic() + timeout
            # Wait in short slices so a forced close() can cancel a stalled
            # synthesis without holding _io_lock until the full timeout.
            while not self._done.wait(timeout=0.05):
                if self._io_abort.is_set():
                    break
                if time.monotonic() >= deadline:
                    break
            if self._io_abort.is_set():
                # Stop the producer before the caller deletes its WAV/part
                # files, so a late reply cannot recreate them after cleanup.
                self._kill_locked()
                return False
            if not self._done.is_set():
                self._log(f"{self._label} TTS worker timed out mid-sentence; restarting it")
                self._kill_locked()
                return False
            if self._req_error is not None:
                self._log(f"{self._label} TTS synthesis failed: {self._req_error}")
                self._req_error = None
                return False
            try:
                return out_path.is_file() and out_path.stat().st_size > 44
            except OSError:
                return False

    def _play(self, wav_path: Path) -> bool:
        try:
            import winsound  # type: ignore
        except ImportError:
            if not self._play_warned:
                self._play_warned = True
                self._log("winsound is unavailable; synthesized speech cannot be played on this platform")
            return False
        try:
            winsound.PlaySound(str(wav_path),
                               winsound.SND_FILENAME | winsound.SND_NODEFAULT)
            return True
        except RuntimeError as exc:
            if not self._play_warned:
                self._play_warned = True
                self._log(f"could not play synthesized speech: {exc}")
            return False

    def _play_if_current(self, path: Path, turn: _SpeechTurn | None) -> bool:
        with self._play_lock:
            return _begin_speech(self._cv, self._io_abort, turn) and self._play(path)

    # -- synthesis cache (static callouts are rendered once and replayed) -----
    def _rate_identity(self) -> str:
        return f"length_scale={self.length_scale}"

    def _extra_identity(self) -> str:
        return ""

    def _cache_identity(self) -> str:
        try:
            st = self.model_path.stat()
            stamp = f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            stamp = "0"
        return (f"{self._label}|{self.model_path.resolve()}|{stamp}|"
                f"{self._rate_identity()}|vol={self.volume:.3f}|{self._extra_identity()}")

    def cache_key(self, text: str) -> str:
        h = hashlib.sha1()
        h.update(self._cache_identity().encode("utf-8"))
        h.update(b"\n")
        h.update(text.encode("utf-8"))
        return h.hexdigest()

    def cache_path_for(self, text: str) -> Path:
        return self._cache_dir / f"{self.cache_key(text)}.wav"

    def cached_path(self, text: str) -> Path | None:
        path = self.cache_path_for(text)
        try:
            if path.is_file() and path.stat().st_size > 44:
                return path
        except OSError:
            pass
        return None

    def _store_cache(self, text: str, wav_path: Path) -> Path | None:
        final = self.cache_path_for(text)
        # A unique staging file per store lets concurrent renders of the same
        # phrase (same final cache key) finish safely without one store
        # replacing or deleting another's .part file.
        part = final.with_name(f"{final.name}.{_unique_temp_tag()}.part")
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            if self._io_abort.is_set():
                return None
            shutil.copyfile(wav_path, part)
            # Serialize the tiny rename in-process; on Windows two concurrent
            # replaces of the same destination can transiently fail. A short
            # retry also covers another process holding the cached file open.
            for attempt in range(4):
                if self._io_abort.is_set():
                    break
                try:
                    with _CACHE_REPLACE_LOCK:
                        if self._io_abort.is_set():
                            break
                        os.replace(part, final)
                    return final
                except OSError:
                    if attempt == 3:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        except OSError:
            pass
        try:
            part.unlink()
        except OSError:
            pass
        return None

    @staticmethod
    def _unlink(path: Path) -> None:
        for candidate in (path, path.with_name(path.name + ".part")):
            try:
                candidate.unlink()
            except OSError:
                pass

    def _speak_sync(self, text: str, *, turn: _SpeechTurn | None = None) -> bool:
        clean = " ".join(str(text).split())
        if not clean:
            return True
        cached = self.cached_path(clean)
        if cached is not None:
            return self._play_if_current(cached, turn)
        out_path = self._next_wav_path()
        try:
            if not self._synthesize(clean, out_path) or self._io_abort.is_set():
                return False
            stored = self._store_cache(clean, out_path)
            return self._play_if_current(stored or out_path, turn)
        finally:
            self._unlink(out_path)

    def _prerender_one(self, text: str) -> None:
        clean = " ".join(str(text).split())
        if not clean or self.cached_path(clean) is not None:
            return
        out_path = self._next_wav_path()
        try:
            if self._synthesize(clean, out_path) and not self._io_abort.is_set():
                self._store_cache(clean, out_path)
        finally:
            self._unlink(out_path)

    # -- public API (same shape as SapiTts) -----------------------------------
    def prewarm(self) -> bool:
        with self._io_lock:
            if self._closed or self._closing.is_set():
                return False
            return self._ensure_proc_locked()

    def speak_sync(self, text: str) -> bool:
        return self._speak_sync(text)

    def _ensure_worker(self) -> None:
        with self._cv:
            if self._closed or (self._worker is not None and self._worker.is_alive()):
                return
            self._worker = threading.Thread(target=self._run_worker,
                                             name=f"{self._label.lower()}-speaker", daemon=True)
            self._worker.start()

    def _run_worker(self) -> None:
        while True:
            with self._cv:
                # Leave a line that needs synthesis in the queue while a
                # background render is running. A cached line at the head
                # (including a newly arrived urgent alert) can still play.
                self._cv.wait_for(lambda: self._closed or (
                    bool(self._pending) and (self._prerender_active is None
                                             or self.cached_path(self._pending[0].text) is not None)))
                if self._closed:
                    return
                item = self._pending.pop(0)
                self._active_speech = turn = _SpeechTurn(item.category)
            try:
                self._speak_sync(item.text, turn=turn)
            finally:
                with self._cv:
                    self._active_speech = None
                    self._cv.notify_all()

    def _run_prerender(self) -> None:
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or (
                    bool(self._prerender) and not self._pending and self._active_speech is None))
                if self._closed:
                    return
                self._prerender_active = text = self._prerender.pop(0)
            try:
                self._prerender_one(text)
            finally:
                with self._cv:
                    self._prerender_active = None
                    self._cv.notify_all()

    def speak(self, text: str, category: str = ANNOUNCE_MANUAL) -> None:
        """Queue an announcement (never blocks the caller).

        ``category`` is structured metadata from the state machine (see
        ``ANNOUNCE_*``). With ``drop_stale`` enabled (the default), stale
        routine announcements in the categories the new one supersedes are
        replaced, while critical alerts are never discarded by routine speech;
        the remaining queue plays highest-priority first. Every announcement is
        still printed to the console by the caller.
        """
        clean = " ".join(str(text).split())
        if not clean:
            return
        with self._cv:
            if self._closed:
                return
            self._announce_seq += 1
            _queue_announcement(self._pending, clean, category,
                                drop_stale=self.drop_stale, seq=self._announce_seq)
            self._cv.notify_all()
        self._ensure_worker()

    def prerender(self, texts: list[str]) -> None:
        """Pre-synthesize static phrases into the cache while the speaker is idle."""
        with self._cv:
            if self._closed:
                return
            queued = set(self._prerender)
            for text in texts:
                clean = " ".join(str(text).split())
                if not clean or clean in queued or clean == self._prerender_active:
                    continue
                if self.cached_path(clean) is not None:
                    continue
                self._prerender.append(clean)
                queued.add(clean)
            if not self._prerender:
                return
            if self._prerender_worker is None or not self._prerender_worker.is_alive():
                self._prerender_worker = threading.Thread(target=self._run_prerender,
                                                          name=f"{self._label.lower()}-prerender",
                                                          daemon=True)
                self._prerender_worker.start()
            self._cv.notify_all()

    def wait_drained(self, timeout: float = 15.0) -> bool:
        end = time.monotonic() + timeout
        with self._cv:
            while self._pending or self._active_speech is not None:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return False
                self._cv.wait(timeout=remaining)
            return True

    def has_pending_speech(self) -> bool:
        """True while a spoken line is preparing, playing or queued (cache pre-rendering
        does not count). Used to pick a safe point for a voice-switch handoff."""
        with self._cv:
            return bool(self._pending) or self._active_speech is not None

    def discard_pending_combat(self) -> int:
        """Drop combat/state announcements that have not started playing.

        Manual speech (test voice, explicit lines) and a line already playing
        are kept. Used when the ship or game session changes so old-ship alerts
        do not speak over the new ship."""
        with self._cv:
            dropped = _discard_combat(self._pending, self._active_speech)
            self._cv.notify_all()
            return dropped

    def close(self, drain: bool = True, timeout: float = 15.0) -> None:
        # Wake any in-progress startup wait immediately, even though the
        # prewarm/loader thread still holds _io_lock until it notices.
        self._closing.set()
        with self._cv:
            if self._closed:
                return
        if drain:
            # Let speech already playing and queued finish (up to timeout).
            # Cache pre-rendering is ignored here and remains abortable.
            self.wait_drained(timeout=timeout)
        # No speech will be accepted now. Interrupt any stalled synthesis
        # (including background cache pre-rendering) so shutdown never waits
        # out the worker's full synthesis timeout while holding _io_lock.
        self._io_abort.set()
        with self._cv:
            if self._closed:
                return
            self._closed = True
            self._prerender.clear()
            self._pending.clear()
            self._cv.notify_all()
            workers = (self._worker, self._prerender_worker)
        deadline = time.monotonic() + 4.0
        for worker in workers:
            if worker is not None and worker.is_alive():
                worker.join(timeout=max(0.0, deadline - time.monotonic()))
        with self._io_lock:
            self._kill_locked()


class KokoroTts(PiperTts):
    """Speaks text with Kokoro-82M (Apache-2.0) through kokoro-onnx.

    Same worker/queue/playback/cache plumbing as :class:`PiperTts`; the worker
    is ``tts/kokoro_worker.py`` loading ``tts/kokoro/kokoro-v1.0.onnx`` and
    ``voices-v1.0.bin``. The default voice is ``af_bella`` (Bella).
    """

    _label = "Kokoro"

    def __init__(self, *, model_path: str | Path, voices_path: str | Path,
                 pylibs_dir: str | Path, worker_script: str | Path,
                 voice: str = "af_bella", lang: str = "", rate: int = 0,
                 volume: int = 100, log: Any = None, python_exe: str | None = None,
                 startup_timeout_s: float = 90.0, drop_stale: bool = True,
                 cache_dir: str | Path | None = None):
        super().__init__(model_path=model_path, pylibs_dir=pylibs_dir,
                         worker_script=worker_script, rate=rate, volume=volume,
                         log=log, python_exe=python_exe,
                         startup_timeout_s=startup_timeout_s, drop_stale=drop_stale,
                         cache_dir=cache_dir)
        self.voices_path = Path(voices_path)
        self.voice = str(voice or "").strip() or "af_bella"
        self.lang = str(lang or "").strip() or kokoro_lang_for_voice(self.voice)
        self.speed = kokoro_rate_to_speed(rate)

    def _rate_identity(self) -> str:
        return f"voice={self.voice}|speed={self.speed}|lang={self.lang}"

    def _extra_identity(self) -> str:
        try:
            st = self.voices_path.stat()
            return f"voices={st.st_size}:{st.st_mtime_ns}"
        except OSError:
            return "voices=0"

    def _validate_assets(self) -> str | None:
        if not self.model_path.is_file():
            return f"Kokoro model not found: {self.model_path}"
        if not self.voices_path.is_file():
            return f"Kokoro voices file not found: {self.voices_path}"
        if not self.worker_script.is_file():
            return f"Kokoro worker script not found: {self.worker_script}"
        if not (self.pylibs_dir / "kokoro_onnx").is_dir():
            return f"kokoro-onnx is not installed in {self.pylibs_dir}"
        return None

    def _worker_args(self) -> list[str]:
        return [
            "--model", str(self.model_path),
            "--voices", str(self.voices_path),
            "--pylibs", str(self.pylibs_dir),
            "--voice", self.voice,
            "--speed", f"{self.speed:.3f}",
            "--lang", self.lang,
            "--volume", f"{self.volume:.3f}",
        ]

    def _request_payload(self, req_id: int, text: str, out_path: Path) -> str:
        # The voice and language travel with every request, so switching the
        # voice (set_voice) does not need a worker restart / model reload.
        return json.dumps({"id": req_id, "text": text, "out": str(out_path),
                           "voice": self.voice, "lang": self.lang})

    def set_voice(self, voice: str) -> None:
        """Switch the speaker voice in place (the worker hot-swaps the style)."""
        name = str(voice or "").strip() or "af_bella"
        if name != self.voice:
            self.voice = name
            self.lang = kokoro_lang_for_voice(name)


def make_tts(cfg: "AppConfig", log: Any = None, *, voice: str | None = None,
             cache_dir: str | Path | None = None,
             drop_stale: bool | None = None) -> "KokoroTts | PiperTts | SapiTts":
    """Build the configured speech engine (Kokoro by default; Piper/SAPI optional).

    ``voice`` / ``cache_dir`` / ``drop_stale`` override the config for this instance
    (used by the voice picker and --voice)."""
    stale = cfg.tts_drop_stale if drop_stale is None else drop_stale
    if cfg.tts_engine == "sapi":
        return SapiTts(voice=cfg.tts_voice if voice is None else voice,
                       rate=cfg.tts_rate, volume=cfg.tts_volume, log=log,
                       drop_stale=stale)
    tts_dir = tts_dir_for_config(cfg)
    chosen = (cfg.tts_voice if voice is None else voice).strip()
    cache_path = Path(cache_dir) if cache_dir is not None else tts_dir / "cache"
    if cfg.tts_engine == "kokoro":
        return KokoroTts(
            model_path=tts_dir / KOKORO_DIRNAME / KOKORO_MODEL_NAME,
            voices_path=tts_dir / KOKORO_DIRNAME / KOKORO_VOICES_NAME,
            pylibs_dir=tts_dir / PIPER_PYLIBS_DIRNAME,
            worker_script=kokoro_worker_path(tts_dir),
            voice=chosen,
            rate=cfg.tts_rate,
            volume=cfg.tts_volume,
            log=log,
            drop_stale=stale,
            cache_dir=cache_path,
        )
    return PiperTts(
        model_path=tts_dir / PIPER_VOICE_DIRNAME / f"{chosen}.onnx",
        pylibs_dir=tts_dir / PIPER_PYLIBS_DIRNAME,
        worker_script=piper_worker_path(tts_dir),
        rate=cfg.tts_rate,
        volume=cfg.tts_volume,
        log=log,
        drop_stale=stale,
        cache_dir=cache_path,
    )


def tts_startup_problem(cfg: "AppConfig") -> str | None:
    """Return why the configured engine's bundled files are missing, or None if they are present."""
    if cfg.tts_engine == "sapi":
        return None
    return make_tts(cfg)._validate_assets()


def _tts_startup_help(problem: str) -> str:
    """Message shown when speech cannot start because the bundled files are missing."""
    return (
        "Speech could not start in ED Shield Callout.\n\n"
        f"{problem}\n\n"
        "This usually means you downloaded the source code (the green Code -> Download ZIP "
        "button gives a folder named ed-shield-callout-main) instead of the ready-to-run "
        "release. The source copy has no TTS models and no bundled libraries.\n\n"
        "Download the full ED-Shield-Callout zip from the Releases page:\n"
        f"{APP_URL}/releases/latest\n\n"
        "Extract the whole ED-Shield-Callout folder, then run ED-Shield-Callout.exe from it."
    )


def _notify_async(text: str, *, error: bool = False) -> None:
    """Show a message box from a short-lived thread so the caller keeps running."""
    threading.Thread(target=_message_box, args=(text, f"{APP_NAME} {APP_VERSION}"),
                     kwargs={"error": error}, daemon=True, name="ed-msgbox").start()


def tts_engine_label(cfg: "AppConfig") -> str:
    if cfg.tts_engine == "sapi":
        return f"Windows SAPI (legacy){f', voice filter {cfg.tts_voice!r}' if cfg.tts_voice else ''}"
    duration = "normal"
    if cfg.tts_rate > 0:
        duration = "faster"
    elif cfg.tts_rate < 0:
        duration = "slower"
    if cfg.tts_engine == "kokoro":
        return (f"Kokoro (open source) voice {cfg.tts_voice!r}, "
                f"speed {kokoro_rate_to_speed(cfg.tts_rate)} ({duration})")
    return f"Piper (open source) voice {cfg.tts_voice!r}, {duration}, length scale {piper_rate_to_length_scale(cfg.tts_rate)}"


# ---------------------------------------------------------------------------
# Journal / Status.json watcher
# ---------------------------------------------------------------------------


def default_journal_dir() -> Path:
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Saved Games" / \
        "Frontier Developments" / "Elite Dangerous"


class StatusWatcher:
    """Reads the official Status.json and tails the newest Journal log (read-only)."""

    # Bounded safety-net rescan. Directory mtime triggers an immediate rescan
    # where the filesystem updates it promptly, but Windows NTFS updates
    # directory timestamps lazily, so this interval is what catches a new
    # Journal.*.log after the game rotates journals. Appends still only stat
    # the cached file.
    JOURNAL_RESCAN_INTERVAL_S = 0.5
    _JOURNAL_NAME = re.compile(
        r"Journal\.(\d{4}-\d{2}-\d{2}(?:T\d{6})?|\d{12})(?:\.(\d+))?\.log",
        re.IGNORECASE,
    )

    def __init__(self, journal_dir: Path | None = None):
        self.journal_dir = Path(journal_dir) if journal_dir else default_journal_dir()
        self._status_mtime_ns: int | None = None
        self._status_path = self.journal_dir / "Status.json"
        self.status: dict[str, Any] | None = None
        self.status_mtime: float = 0.0
        self._journal_path: Path | None = None
        self._journal_offset: int = 0
        self._journal_partial: bytes = b""
        self._journal_initialized = False
        self._journal_dir_mtime_ns: int | None = None
        self._journal_next_scan = 0.0
        self._journal_file_id: tuple[int, int] | None = None
        self._journal_key: tuple[int, int, int, str] | None = None
        self._journal_active_gone = False
        self._journal_archives: set[Path] = set()

    @staticmethod
    def _file_id(st: os.stat_result) -> tuple[int, int]:
        return int(getattr(st, "st_dev", 0)), int(getattr(st, "st_ino", 0))

    @classmethod
    def _journal_order(cls, path: Path, st: os.stat_result) -> tuple[int, int, int, str]:
        match = cls._JOURNAL_NAME.fullmatch(path.name)
        if match is not None:
            stamp, part = match.groups()
            if len(stamp) == 12:  # older YYMMDDhhmmss filename format
                stamp = "20" + stamp
            else:
                stamp = stamp.replace("-", "").upper().replace("T", "").ljust(14, "0")
            return 1, int(stamp), int(part or 0), path.name
        # Keep mtime ordering for nonstandard names, below actual game journals.
        return 0, st.st_mtime_ns, 0, path.name

    def read_status(self) -> dict[str, Any] | None:
        """Re-read Status.json only when its mtime changed. Returns last known dict."""
        try:
            st = self._status_path.stat()
        except OSError:
            return None
        if self._status_mtime_ns != st.st_mtime_ns:
            try:
                raw = self._status_path.read_text(encoding="utf-8", errors="replace")
                data = json.loads(raw)
            except (OSError, ValueError):
                return self.status
            self._status_mtime_ns = st.st_mtime_ns
            self.status = data if isinstance(data, dict) else None
            self.status_mtime = st.st_mtime
        return self.status

    def status_fuel_hint(self, max_age_s: float = 5.0) -> tuple[float, float] | None:
        data = self.status
        if not isinstance(data, dict):
            return None
        if time.time() - self.status_mtime > max_age_s:
            return None
        fuel = data.get("Fuel")
        if not isinstance(fuel, dict):
            return None
        try:
            main = float(fuel["FuelMain"])
            res = float(fuel["FuelReservoir"])
        except (KeyError, TypeError, ValueError):
            return None
        if not (math.isfinite(main) and math.isfinite(res)):
            return None
        if main <= 0.0 and res <= 0.0:
            return None
        return main, res

    def status_flags(self) -> int | None:
        data = self.status
        if not isinstance(data, dict):
            return None
        flags = data.get("Flags")
        return int(flags) if isinstance(flags, (int, float)) else None

    def _latest_journal(self) -> Path | None:
        try:
            entries = list(self.journal_dir.glob("Journal.*.log"))
        except OSError:
            return None
        best: Path | None = None
        best_key: tuple[int, int, int, str] | None = None
        for p in entries:
            if p in self._journal_archives:
                # A known archived journal must not win candidate selection just
                # because its mtime was touched; keep looking for an eligible
                # journal so a genuine new one is still picked up immediately.
                continue
            try:
                key = self._journal_order(p, p.stat())
            except OSError:
                continue  # rotated away between glob and stat
            if best_key is None or key > best_key:
                best, best_key = p, key
        return best

    def _dir_mtime_ns(self) -> int | None:
        try:
            return self.journal_dir.stat().st_mtime_ns
        except OSError:
            return None

    def _read_journal_events(self, path: Path, size: int) -> list[dict[str, Any]]:
        """Read newly appended complete lines from ``path`` after ``_journal_offset``.

        ``size`` is the file size observed for ``path``; a smaller size means the
        file was truncated. Any trailing partial line is kept for the next read
        of the SAME file; callers reset it before switching to another file."""
        if size < self._journal_offset:
            self._journal_offset = 0
            self._journal_partial = b""
        if size == self._journal_offset:
            return []
        try:
            with open(path, "rb") as fh:
                fh.seek(self._journal_offset)
                chunk = fh.read()
        except OSError:
            return []
        if not chunk:
            return []
        self._journal_offset += len(chunk)
        data = self._journal_partial + chunk
        lines = data.split(b"\n")
        self._journal_partial = lines.pop()
        events: list[dict[str, Any]] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(ev, dict):
                events.append(ev)
        return events

    def poll_journal(self) -> list[dict[str, Any]]:
        """Return journal events appended since the last call (first call starts at EOF).

        The active journal file is cached: appends are read on every call with
        one stat, and the directory is only rescanned when its mtime changes
        (file created/rotated), the cached file disappears, or the bounded
        safety-net interval elapses. On rotation any unread complete lines at
        the end of the previous journal are delivered before the new journal's
        lines (in order, once); a partial line is never carried across files.
        Deletion, truncation and same-name replacement are handled too. If the
        active journal disappears and only an older archived journal remains,
        that archive is not replayed; a genuinely newer journal is still
        picked up from its start."""
        now = time.monotonic()
        cached_path = self._journal_path
        cached_size: int | None = None
        cached_missing = False
        if cached_path is not None:
            try:
                st = cached_path.stat()
            except OSError:
                cached_missing = True
            else:
                cached_size = st.st_size
                self._journal_key = self._journal_order(cached_path, st)
                if self._journal_active_gone:
                    # The active journal was absent on an earlier scan and this
                    # path is now present again: read it as a fresh session.
                    self._journal_offset = 0
                    self._journal_partial = b""
                    self._journal_file_id = None
                    self._journal_active_gone = False
                file_id = self._file_id(st)
                if self._journal_file_id is not None and file_id != self._journal_file_id:
                    # Same filename now points at a different file (replaced):
                    # restart from the beginning instead of trusting the old offset.
                    self._journal_offset = 0
                    self._journal_partial = b""
                self._journal_file_id = file_id
        dir_mtime = self._dir_mtime_ns()
        need_scan = (cached_path is None or cached_missing
                     or dir_mtime != self._journal_dir_mtime_ns
                     or now >= self._journal_next_scan)
        if not need_scan:
            if cached_path is None or cached_size is None:
                return []
            if not self._journal_initialized:
                self._journal_offset = cached_size
                self._journal_partial = b""
                self._journal_initialized = True
                return []
            return self._read_journal_events(cached_path, cached_size)

        self._journal_dir_mtime_ns = dir_mtime
        self._journal_next_scan = now + self.JOURNAL_RESCAN_INTERVAL_S
        scanned = self._latest_journal()
        if scanned is None:
            if cached_path is not None and cached_missing:
                self._journal_active_gone = True
            return []
        if cached_path is None or not self._journal_initialized:
            # First attach: start at the end of the current journal silently.
            try:
                st = scanned.stat()
            except OSError:
                return []
            self._journal_path = scanned
            self._journal_offset = st.st_size
            self._journal_partial = b""
            self._journal_file_id = self._file_id(st)
            scanned_key = self._journal_order(scanned, st)
            self._journal_key = scanned_key
            self._journal_initialized = True
            self._journal_active_gone = False
            # Existing journals at or below the active journal's order are
            # archives, even if their mtime changes later.
            archives: set[Path] = set()
            try:
                candidates = list(self.journal_dir.glob("Journal.*.log"))
            except OSError:
                candidates = []
            for candidate in candidates:
                if candidate == scanned:
                    continue
                try:
                    cand_st = candidate.stat()
                except OSError:
                    continue
                if self._journal_order(candidate, cand_st) <= scanned_key:
                    archives.add(candidate)
            self._journal_archives = archives
            return []

        events: list[dict[str, Any]] = []
        if scanned != cached_path:
            try:
                scanned_st = scanned.stat()
            except OSError:
                return []
            scanned_key = self._journal_order(scanned, scanned_st)
            cached_key = self._journal_key
            if scanned in self._journal_archives or (
                    cached_key is not None and scanned_key <= cached_key):
                # Older archived journal left behind after the active journal
                # disappeared. Never treat its history as a new session; keep
                # the active cursor and wait for a genuinely newer journal.
                self._journal_archives.add(scanned)
                if cached_missing or cached_size is None:
                    self._journal_active_gone = True
                    return []
                return self._read_journal_events(cached_path, cached_size)
            # Rotation: finish the old file before resetting the offset for the
            # new one, so complete events written just before the switch are not
            # lost. The old partial line is intentionally dropped (never joined
            # with the new journal's bytes).
            if not cached_missing and cached_size is not None:
                events.extend(self._read_journal_events(cached_path, cached_size))
            if cached_path is not None:
                self._journal_archives.add(cached_path)
            self._journal_archives.discard(scanned)
            self._journal_path = scanned
            self._journal_offset = 0
            self._journal_partial = b""
            self._journal_file_id = self._file_id(scanned_st)
            self._journal_key = scanned_key
            self._journal_active_gone = False
            events.extend(self._read_journal_events(scanned, scanned_st.st_size))
            return events

        if cached_missing or cached_size is None:
            # The scan found the cached path even though the initial stat
            # failed: it appeared while polling. Read it from the start.
            try:
                scanned_st = scanned.stat()
            except OSError:
                return events
            self._journal_offset = 0
            self._journal_partial = b""
            self._journal_file_id = self._file_id(scanned_st)
            self._journal_key = self._journal_order(scanned, scanned_st)
            self._journal_active_gone = False
            events.extend(self._read_journal_events(scanned, scanned_st.st_size))
            return events

        events.extend(self._read_journal_events(cached_path, cached_size))
        return events


# ---------------------------------------------------------------------------
# HUD overlay (optional, Windows layered window)
# ---------------------------------------------------------------------------
# Pillow is bundled in tts/pylibs (next to the TTS packages) so a fresh copy of
# the folder works without a separate pip install. A system Pillow still wins.
_BUNDLED_PYLIBS = SCRIPT_DIR / "tts" / "pylibs"
if _BUNDLED_PYLIBS.is_dir() and str(_BUNDLED_PYLIBS) not in sys.path:
    sys.path.append(str(_BUNDLED_PYLIBS))
try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
    _PIL_AVAILABLE = True
except Exception:  # pragma: no cover - Pillow is optional
    _PIL_AVAILABLE = False

HUD_W = 440
HUD_TOAST_H = 62
HUD_GAP = 10
HUD_PANEL_H_HULL = 214
HUD_PANEL_H_NO_HULL = 188

HUD_AMBER = (255, 143, 43)
HUD_AMBER_TEXT = (255, 207, 150)
HUD_RED = (255, 90, 60)
HUD_RED_TEXT = (255, 179, 163)
HUD_CYAN = (95, 212, 255)
HUD_CYAN_TEXT = (190, 238, 255)
HUD_SEARCH = (176, 146, 104)

_HUD_FONT_CACHE: dict[tuple[str, int], Any] = {}
_HUD_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_HUD_FONT_FILES = {
    "bold": ("segoeuib.ttf", "bahnschrift.ttf", "arialbd.ttf"),
    "regular": ("segoeui.ttf", "bahnschrift.ttf", "arial.ttf"),
}


def _hud_font(kind: str, size: int):
    key = (kind, int(size))
    cached = _HUD_FONT_CACHE.get(key)
    if cached is not None:
        return cached
    font = None
    for name in _HUD_FONT_FILES.get(kind, _HUD_FONT_FILES["regular"]):
        path = _HUD_FONT_DIR / name
        try:
            if path.exists():
                font = ImageFont.truetype(str(path), int(size))
                break
        except Exception:
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=int(size))
        except Exception:
            font = ImageFont.load_default()
    _HUD_FONT_CACHE[key] = font
    return font


def _tracked_width(draw, text: str, font, tracking: float = 0.0) -> float:
    if tracking <= 0:
        return draw.textlength(text, font=font)
    return sum(draw.textlength(ch, font=font) for ch in text) + tracking * max(0, len(text) - 1)


def _text_tracked(draw, xy: tuple[float, float], text: str, font, fill,
                  tracking: float = 0.0) -> float:
    """Draw left-baseline text with optional letter spacing; returns the end x."""
    x, y = xy
    if tracking <= 0:
        draw.text((x, y), text, font=font, fill=fill, anchor="ls")
        return x + draw.textlength(text, font=font)
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill, anchor="ls")
        x += draw.textlength(ch, font=font) + tracking
    return x - tracking


def _fit_font(draw, text: str, kind: str, size: int, max_width: float, min_size: int = 9):
    size = int(size)
    while size > min_size:
        font = _hud_font(kind, size)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 1
    return _hud_font(kind, min_size)


def _dashed_rect(draw, box: tuple[int, int, int, int], fill, *, width: int = 2,
                 dash: int = 9, gap: int = 6) -> None:
    """Dashed rectangle outline (Pillow has no dashed stroke)."""
    x0, y0, x1, y1 = box
    x = x0
    while x < x1:
        draw.line((x, y0, min(x + dash, x1), y0), fill=fill, width=width)
        draw.line((x, y1, min(x + dash, x1), y1), fill=fill, width=width)
        x += dash + gap
    y = y0
    while y < y1:
        draw.line((x0, y, x0, min(y + dash, y1)), fill=fill, width=width)
        draw.line((x1, y, x1, min(y + dash, y1)), fill=fill, width=width)
        y += dash + gap


def anchor_hud_position(anchor: str, margin_x: int, margin_y: int,
                        w: int, h: int, sw: int, sh: int) -> tuple[int, int]:
    """Top-left pixel for a corner-anchored HUD of size w x h on an sw x sh screen."""
    if anchor == "top-left":
        x, y = margin_x, margin_y
    elif anchor == "top-right":
        x, y = sw - margin_x - w, margin_y
    elif anchor == "bottom-right":
        x, y = sw - margin_x - w, sh - margin_y - h
    else:
        x, y = margin_x, sh - margin_y - h
    return max(0, min(x, max(0, sw - w))), max(0, min(y, max(0, sh - h)))


def clamp_hud_position(x: int, y: int, w: int, h: int,
                       vx: int, vy: int, vw: int, vh: int) -> tuple[int, int]:
    """Clamp a free HUD top-left so the whole panel stays inside the screen rect."""
    x = max(vx, min(int(x), max(vx, vx + vw - w)))
    y = max(vy, min(int(y), max(vy, vy + vh - h)))
    return x, y


@dataclass
class HudSnapshot:
    mode: str = "searching"          # "searching" | "live"
    ratio: float = 0.0
    hull_ratio: float | None = None
    shield_max_mj: float | None = None
    shields_up: bool | None = None
    armed_text: str = ""
    restore_text: str = ""
    warning: bool = False
    offline: bool = False
    toast_text: str = ""
    toast_kind: str = ""             # "warning" | "recovery" | "hull"
    toast_started: float = 0.0
    toast_until: float = 0.0
    toast_priority: int = 0
    hot_threshold: float | None = None
    ticks: tuple[float, ...] = ()
    hull_thresholds: tuple[float, ...] = ()
    hull_hot: float | None = None
    poll_hz: float = 20.0


def format_poll_hz(hz: float) -> str:
    """Compact poll-rate text for the HUD status label (20 -> "20", 12.5 -> "12.5")."""
    value = float(hz)
    if abs(value - round(value)) < 0.05:
        return f"{value:.0f}"
    return f"{value:.1f}"


def render_hud(snap: HudSnapshot, now: float, *, show_hull: bool, toast_seconds: float,
               opacity: float = 0.95, scale: float = 1.0, move_hint: bool = False):
    """Render one HUD frame (RGBA) at 1x, then apply opacity and scale.

    ``move_hint`` draws the "drag to move" mode frame (dashed outline + footer
    hint instead of the armed/restore lists)."""
    panel_h = HUD_PANEL_H_HULL if show_hull else HUD_PANEL_H_NO_HULL
    total_h = HUD_TOAST_H + HUD_GAP + panel_h
    img = Image.new("RGBA", (HUD_W, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")

    # ---- toast / offline banner ------------------------------------------
    toast_active = bool(snap.toast_text) and now < snap.toast_until
    offline_banner = (not toast_active) and snap.mode == "live" and snap.offline
    if toast_active or offline_banner:
        if toast_active:
            kind = snap.toast_kind or "warning"
            text = snap.toast_text.upper()
            if kind == "recovery":
                accent, text_col, bg = HUD_CYAN, HUD_CYAN_TEXT, (14, 30, 38, 200)
                sub = "SHIELD RECOVERY"
            elif kind == "hull":
                accent, text_col, bg = HUD_RED, HUD_RED_TEXT, (46, 10, 7, 200)
                sub = "HULL WARNING"
            else:
                accent, text_col, bg = HUD_RED, HUD_RED_TEXT, (46, 10, 7, 200)
                sub = "SHIELD WARNING"
            frac = max(0.0, min(1.0, (snap.toast_until - now) / max(0.1, toast_seconds)))
        else:
            accent, text_col, bg = HUD_RED, HUD_RED_TEXT, (46, 10, 7, 200)
            text = "SHIELDS OFFLINE"
            sub = "TAKE EVASIVE MANEUVERS"
            frac = 1.0
        draw.rounded_rectangle((0, 0, HUD_W - 1, HUD_TOAST_H - 1), radius=8,
                               fill=bg, outline=(*accent, 220), width=1)
        tri = [(27, 12), (43, 43), (11, 43)]
        draw.polygon(tri, fill=(*accent, 45))
        draw.line(tri + [tri[0]], fill=(*accent, 255), width=2, joint="curve")
        draw.rounded_rectangle((25, 21, 29, 33), radius=2, fill=(*text_col, 255))
        draw.ellipse((25, 36, 29, 40), fill=(*text_col, 255))
        max_w = HUD_W - 54 - 14
        f_main = _fit_font(draw, text, "bold", 18, max_w, 10)
        draw.text((54, 29), text, font=f_main, fill=(*text_col, 255), anchor="ls")
        _text_tracked(draw, (54, 46), sub, _hud_font("regular", 10), (*accent, 200), 1.8)
        if toast_active:
            draw.rounded_rectangle((14, HUD_TOAST_H - 7, HUD_W - 15, HUD_TOAST_H - 5), radius=1,
                                   fill=(*accent, 60))
            w = int((HUD_W - 29) * frac)
            if w > 1:
                draw.rounded_rectangle((14, HUD_TOAST_H - 7, 14 + w, HUD_TOAST_H - 5), radius=1,
                                       fill=(*accent, 255))

    # ---- main panel -------------------------------------------------------
    py = HUD_TOAST_H + HUD_GAP
    searching = snap.mode != "live"
    warn = (not searching) and (snap.warning or snap.offline)
    if searching:
        accent = HUD_SEARCH
        label_col = (214, 190, 156, 220)
        main_col = (226, 208, 180, 235)
        dim_col = (200, 178, 148, 150)
    elif warn:
        accent = HUD_RED
        label_col = (255, 200, 185, 235)
        main_col = HUD_RED_TEXT
        dim_col = (255, 180, 160, 150)
    else:
        accent = HUD_AMBER
        label_col = (255, 190, 120, 235)
        main_col = HUD_AMBER_TEXT
        dim_col = (255, 180, 110, 150)

    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.rounded_rectangle((1, py + 1, HUD_W - 2, py + panel_h - 2), radius=9,
                         outline=(*accent, 120), width=2)
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(7)))
    draw = ImageDraw.Draw(img, "RGBA")

    draw.rounded_rectangle((0, py, HUD_W - 1, py + panel_h - 1), radius=9,
                           fill=(9, 12, 18, 208), outline=(*accent, 160), width=1)
    draw.rounded_rectangle((0, py + 14, 3, py + panel_h - 15), radius=2, fill=(*accent, 255))

    # header
    _text_tracked(draw, (22, py + 27), "SHIELDS", _hud_font("bold", 14), label_col, 4.0)
    if searching:
        dot_col = (150, 150, 150, 200)
        status_text = "SEARCHING FOR SHIP"
    elif snap.offline:
        dot_col = (*HUD_RED, 255)
        status_text = "OFFLINE"
    else:
        dot_col = (*accent, 255)
        status_text = f"LIVE · {format_poll_hz(snap.poll_hz)} Hz"
    f_status = _hud_font("regular", 10)
    sw = _tracked_width(draw, status_text, f_status, 2.0)
    sx = HUD_W - 22 - sw
    draw.ellipse((sx - 13, py + 18, sx - 6, py + 25), fill=dot_col)
    _text_tracked(draw, (sx, py + 26), status_text, f_status, dim_col, 2.0)

    # big number + MJ
    big_base = py + 112
    if searching:
        draw.text((22, big_base), "—", font=_hud_font("bold", 64), fill=main_col, anchor="ls")
        draw.text((HUD_W - 22, py + 96), "WAITING", font=_hud_font("bold", 15),
                  fill=main_col, anchor="rs")
        draw.text((HUD_W - 22, py + 112), "for Elite Dangerous", font=_hud_font("regular", 11),
                  fill=dim_col, anchor="rs")
    else:
        pct = max(0.0, min(100.0, snap.ratio * 100.0))
        num = f"{pct:.1f}"
        f_big = _hud_font("bold", 74)
        f_pct = _hud_font("bold", 38)
        draw.text((22, big_base), num, font=f_big, fill=main_col, anchor="ls")
        nw = draw.textlength(num, font=f_big)
        draw.text((22 + nw + 3, big_base), "%", font=f_pct,
                  fill=(*main_col[:3], 220), anchor="ls")
        if snap.shield_max_mj is not None:
            mj_main = f"{snap.ratio * snap.shield_max_mj:,.0f} MJ"
            mj_sub = f"of {snap.shield_max_mj:,.0f} MJ max"
        else:
            mj_main = "— MJ"
            mj_sub = "max unknown"
        draw.text((HUD_W - 22, py + 96), mj_main, font=_hud_font("bold", 16),
                  fill=main_col, anchor="rs")
        draw.text((HUD_W - 22, py + 112), mj_sub, font=_hud_font("regular", 10),
                  fill=dim_col, anchor="rs")

    # shield bar
    bx0, bx1 = 22, HUD_W - 22
    by0 = py + 126
    bh = 18
    draw.rounded_rectangle((bx0, by0, bx1, by0 + bh), radius=3, fill=(0, 0, 0, 140),
                           outline=(*accent, 130), width=1)
    inner_w = (bx1 - bx0) - 2
    if not searching:
        fw = int(inner_w * max(0.0, min(1.0, snap.ratio)))
        if fw > 0:
            draw.rounded_rectangle((bx0 + 1, by0 + 1, bx0 + 1 + fw, by0 + bh - 1), radius=2,
                                   fill=(*accent, 235))
    for seg_x in range(bx0 + 10, bx1 - 2, 11):
        draw.line((seg_x, by0 + 1, seg_x, by0 + bh - 1), fill=(9, 12, 18, 235), width=2)
    for t in snap.ticks:
        tx = bx0 + 1 + int(inner_w * (t / 100.0))
        hot = snap.hot_threshold is not None and abs(t - snap.hot_threshold) < 1e-6
        if hot:
            draw.line((tx, by0, tx, by0 + bh), fill=(*HUD_RED, 255), width=2)
        else:
            draw.line((tx, by0, tx, by0 + bh), fill=(255, 225, 190, 110), width=1)
        f_t = _hud_font("bold" if hot else "regular", 11)
        draw.text((tx, by0 + bh + 15), fmt_pct(t), font=f_t,
                  fill=(*HUD_RED, 255) if hot else dim_col, anchor="ms")

    # hull row
    if show_hull:
        hy = py + 172
        _text_tracked(draw, (22, hy + 9), "HULL", _hud_font("bold", 11), label_col, 3.0)
        hx0, hx1 = 78, 372
        hull_hot = snap.hull_hot
        draw.rounded_rectangle((hx0, hy, hx1, hy + 8), radius=2, fill=(0, 0, 0, 140),
                               outline=(*accent, 110), width=1)
        if not searching and snap.hull_ratio is not None:
            hw = int((hx1 - hx0 - 2) * max(0.0, min(1.0, snap.hull_ratio)))
            if hw > 0:
                hull_fill = (*HUD_RED, 235) if hull_hot is not None else (255, 150, 60, 235)
                draw.rounded_rectangle((hx0 + 1, hy + 1, hx0 + 1 + hw, hy + 7), radius=1,
                                       fill=hull_fill)
        for t in snap.hull_thresholds:
            if 0.0 <= t <= 100.0:
                tx = hx0 + 1 + int((hx1 - hx0 - 2) * (t / 100.0))
                if hull_hot is not None and abs(t - hull_hot) < 1e-6:
                    draw.line((tx, hy - 3, tx, hy + 11), fill=(*HUD_RED, 255), width=2)
                else:
                    draw.line((tx, hy, tx, hy + 8), fill=(255, 225, 190, 130), width=1)
        hull_txt = "—" if (searching or snap.hull_ratio is None) else f"{snap.hull_ratio * 100:.0f}%"
        hull_txt_col = HUD_RED_TEXT if hull_hot is not None else main_col
        draw.text((HUD_W - 22, hy + 9), hull_txt, font=_hud_font("bold", 14),
                  fill=hull_txt_col, anchor="rs")
        sep_y = py + 192
    else:
        sep_y = py + 166

    # footer
    draw.line((22, sep_y, HUD_W - 22, sep_y), fill=(*accent, 60), width=1)
    fy = sep_y + 14
    if move_hint:
        hint = "DRAG TO MOVE  ·  RIGHT-CLICK TO LOCK"
        f_hint = _hud_font("bold", 11)
        hint_w = _tracked_width(draw, hint, f_hint, 1.3)
        _text_tracked(draw, ((HUD_W - hint_w) / 2.0, fy), hint, f_hint,
                      (*HUD_CYAN_TEXT, 255), 1.3)
    else:
        f_foot = _hud_font("regular", 10)
        f_foot_b = _hud_font("bold", 10)
        armed = snap.armed_text if (not searching and snap.armed_text and snap.armed_text != "(none)") else "—"
        restore = snap.restore_text if (not searching and snap.restore_text and snap.restore_text != "(none)") else "—"
        right_text = "RESTORE " + restore
        right_w = _tracked_width(draw, right_text, f_foot, 1.4)
        left_max = HUD_W - 44 - right_w - 14
        left_text = "ARMED " + armed
        size = 10
        while size > 7 and _tracked_width(draw, left_text, _hud_font("regular", size), 1.4) > left_max:
            size -= 1
        f_left = _hud_font("regular", size)
        f_left_b = _hud_font("bold", size)
        x = _text_tracked(draw, (22, fy), "ARMED ", f_left, dim_col, 1.4)
        _text_tracked(draw, (x + 2, fy), armed, f_left_b, (*main_col[:3], 220), 1.4)
        rx = HUD_W - 22 - right_w
        rx = _text_tracked(draw, (rx, fy), "RESTORE ", f_foot, dim_col, 1.4)
        _text_tracked(draw, (rx + 2, fy), restore, f_foot_b, (*main_col[:3], 220), 1.4)

    if move_hint:
        _dashed_rect(draw, (1, 1, HUD_W - 2, total_h - 2), (*HUD_CYAN, 235), width=2)

    if opacity < 0.999:
        r, g, b, a = img.split()
        a = a.point(lambda v: int(v * opacity))
        img = Image.merge("RGBA", (r, g, b, a))
    if abs(scale - 1.0) > 1e-6:
        img = img.resize((max(1, int(round(HUD_W * scale))),
                          max(1, int(round(total_h * scale)))), Image.LANCZOS)
    return img


if os.name == "nt":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                  wintypes.WPARAM, wintypes.LPARAM)

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    class _BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_ubyte),
            ("BlendFlags", ctypes.c_ubyte),
            ("SourceConstantAlpha", ctypes.c_ubyte),
            ("AlphaFormat", ctypes.c_ubyte),
        ]

    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    _user32.RegisterClassW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
        ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
    ]
    _user32.UpdateLayeredWindow.restype = wintypes.BOOL
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = ctypes.c_ssize_t
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetCapture.argtypes = [wintypes.HWND]
    _user32.SetCapture.restype = wintypes.HWND
    _user32.ReleaseCapture.argtypes = []
    _user32.ReleaseCapture.restype = wintypes.BOOL
    _user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadCursorW.restype = wintypes.HANDLE
    _user32.SetCursor.argtypes = [wintypes.HANDLE]
    _user32.SetCursor.restype = wintypes.HANDLE
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.DeleteDC.restype = wintypes.BOOL
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    _WS_POPUP = 0x80000000
    _WS_EX_LAYERED = 0x00080000
    _WS_EX_TRANSPARENT = 0x00000020
    _WS_EX_TOOLWINDOW = 0x00000080
    _WS_EX_TOPMOST = 0x00000008
    _WS_EX_NOACTIVATE = 0x08000000
    _SW_HIDE = 0
    _SW_SHOWNOACTIVATE = 4
    _HWND_TOPMOST = -1
    _SWP_NOACTIVATE = 0x0010
    _SWP_SHOWWINDOW = 0x0040
    _ULW_ALPHA = 2
    _AC_SRC_OVER = 0
    _AC_SRC_ALPHA = 1
    _PM_REMOVE = 0x0001
    _WM_DESTROY = 0x0002
    _WM_ERASEBKGND = 0x0014
    _WM_NCHITTEST = 0x0084
    _WM_QUIT = 0x0012
    _HTTRANSPARENT = -1
    _HTCLIENT = 1
    _WM_MOUSEACTIVATE = 0x0021
    _MA_NOACTIVATE = 3
    _WM_SETCURSOR = 0x0020
    _WM_MOUSEMOVE = 0x0200
    _WM_LBUTTONDOWN = 0x0201
    _WM_LBUTTONUP = 0x0202
    _WM_RBUTTONUP = 0x0205
    _WM_CAPTURECHANGED = 0x0215
    _GWL_EXSTYLE = -20
    _SWP_NOSIZE = 0x0001
    _SWP_NOZORDER = 0x0004
    _SWP_NOMOVE = 0x0002
    _SWP_FRAMECHANGED = 0x0020
    _IDC_SIZEALL = 32646
    _SM_XVIRTUALSCREEN, _SM_YVIRTUALSCREEN = 76, 77
    _SM_CXVIRTUALSCREEN, _SM_CYVIRTUALSCREEN = 78, 79

    def _virtual_screen_rect() -> tuple[int, int, int, int]:
        """(x, y, width, height) of the whole virtual desktop (all monitors)."""
        vx = _user32.GetSystemMetrics(_SM_XVIRTUALSCREEN)
        vy = _user32.GetSystemMetrics(_SM_YVIRTUALSCREEN)
        vw = _user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)
        vh = _user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)
        if vw <= 0 or vh <= 0:
            return 0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)
        return int(vx), int(vy), int(vw), int(vh)

    def _enable_dpi_awareness() -> None:
        try:
            fn = _user32.SetProcessDpiAwarenessContext
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = wintypes.BOOL
            fn(ctypes.c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            return
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    def _foreground_pid() -> int | None:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None

    # -- system tray (Shell_NotifyIconW) --------------------------------------
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", _GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    _user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _user32.LoadImageW.restype = wintypes.HANDLE
    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadIconW.restype = wintypes.HICON
    _user32.DestroyIcon.argtypes = [wintypes.HICON]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
    _user32.TrackPopupMenu.restype = ctypes.c_int
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                    wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = ctypes.c_int

    _TRAY_ICON_W = 1
    _TRAY_CALLBACK = 0x8000 + 17  # WM_APP + 17
    _NIM_ADD, _NIM_DELETE = 0, 2
    _NIF_MESSAGE, _NIF_ICON, _NIF_TIP = 0x1, 0x2, 0x4
    _IMAGE_ICON = 1
    _LR_LOADFROMFILE, _LR_DEFAULTSIZE = 0x10, 0x40
    _MF_STRING, _MF_SEPARATOR, _MF_GRAYED = 0x0, 0x800, 0x1
    _TPM_RIGHTBUTTON, _TPM_RETURNCMD = 0x2, 0x100
    _WM_CLOSE = 0x0010
    _WM_NULL = 0x0
    _IDI_APPLICATION = 32512


class TrayIcon:
    """System-tray icon with a right-click menu (used when live mode has no console)."""

    MENU_STATUS = 0
    MENU_TEST = 1
    MENU_VOICE = 2
    MENU_LOG = 3
    MENU_QUIT = 4
    MENU_MOVE = 5
    MENU_RESET_HUD = 6

    def __init__(self, *, icon_path: str | Path | None = None,
                 tooltip: str = "ED Shield Callout", has_log: bool = False,
                 has_hud: bool = False, hud_moving: Any = None,
                 log_warn: Any = None):
        self._icon_path = Path(icon_path) if icon_path else None
        self._tooltip = str(tooltip)[:127]
        self._has_log = bool(has_log)
        self._has_hud = bool(has_hud)
        self._hud_moving = hud_moving
        self._log_warn = log_warn or (lambda _m: None)
        self._status = "Running"
        self._actions: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error = ""
        self._hwnd = None
        self._hicon = None
        self._class_name = ""
        self._wndproc = None
        self._class_registered = False
        self._nid: Any = None

    # -- public API ----------------------------------------------------------
    def start(self) -> bool:
        if os.name != "nt":
            self._log_warn("System tray icon is only supported on Windows.")
            return False
        self._thread = threading.Thread(target=self._thread_main, name="ed-tray", daemon=True)
        self._thread.start()
        if not self._ready.wait(4.0):
            self._log_warn("Tray icon timed out while starting.")
            return False
        if self._error:
            self._log_warn(f"Tray icon failed to start: {self._error}")
            return False
        return True

    def stop(self) -> None:
        hwnd = self._hwnd
        if self._thread is not None and hwnd:
            try:
                _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def get_action(self) -> str | None:
        """Return the next menu action (``test`` / ``voice`` / ``move`` / ``reset_hud`` /
        ``log`` / ``quit``) or None."""
        try:
            return self._actions.get_nowait()
        except queue.Empty:
            return None

    def set_status(self, text: str) -> None:
        """Text shown as the disabled first line of the tray menu."""
        self._status = str(text)[:100]

    # -- tray thread ---------------------------------------------------------
    def _thread_main(self) -> None:
        try:
            self._create_window()
        except Exception as exc:
            self._error = str(exc) or exc.__class__.__name__
            self._ready.set()
            self._cleanup()
            return
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while True:
                result = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            self._error = str(exc) or exc.__class__.__name__
        finally:
            self._cleanup()

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == _TRAY_CALLBACK:
            event = int(lparam) & 0xFFFF
            if event in (_WM_RBUTTONUP, _WM_LBUTTONUP):
                self._show_menu(hwnd)
            return 0
        if msg == _WM_CLOSE:
            _user32.DestroyWindow(hwnd)
            return 0
        if msg == _WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_menu(self, hwnd) -> None:
        menu = _user32.CreatePopupMenu()
        if not menu:
            return
        try:
            _user32.AppendMenuW(menu, _MF_STRING | _MF_GRAYED, self.MENU_STATUS, self._status)
            _user32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, _MF_STRING, self.MENU_TEST, "Test voice")
            _user32.AppendMenuW(menu, _MF_STRING, self.MENU_VOICE, "Voice picker...")
            if self._has_hud:
                moving = False
                if self._hud_moving is not None:
                    try:
                        moving = bool(self._hud_moving())
                    except Exception:
                        moving = False
                _user32.AppendMenuW(menu, _MF_STRING, self.MENU_MOVE,
                                    "Lock HUD position" if moving else "Move HUD...")
                _user32.AppendMenuW(menu, _MF_STRING, self.MENU_RESET_HUD, "Reset HUD position")
            if self._has_log:
                _user32.AppendMenuW(menu, _MF_STRING, self.MENU_LOG, "Open log file")
            _user32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, _MF_STRING, self.MENU_QUIT, "Quit ED Shield Callout")
            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(hwnd)
            command = int(_user32.TrackPopupMenu(
                menu, _TPM_RIGHTBUTTON | _TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None))
            _user32.PostMessageW(hwnd, _WM_NULL, 0, 0)
            mapping = {self.MENU_TEST: "test", self.MENU_VOICE: "voice",
                       self.MENU_MOVE: "move", self.MENU_RESET_HUD: "reset_hud",
                       self.MENU_LOG: "log", self.MENU_QUIT: "quit"}
            action = mapping.get(command)
            if action:
                self._actions.put(action)
        finally:
            _user32.DestroyMenu(menu)

    def _create_window(self) -> None:
        hinst = _kernel32.GetModuleHandleW(None)
        self._class_name = f"EDShieldCalloutTray{os.getpid()}_{id(self)}"
        self._wndproc = _WNDPROC(self._on_message)
        wc = _WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._wndproc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        if not _user32.RegisterClassW(ctypes.byref(wc)):
            raise OSError(f"RegisterClassW failed (error {ctypes.get_last_error()})")
        self._class_registered = True
        self._hwnd = _user32.CreateWindowExW(0, self._class_name, self._class_name, 0,
                                             0, 0, 0, 0, None, None, hinst, None)
        if not self._hwnd:
            raise OSError(f"CreateWindowExW failed (error {ctypes.get_last_error()})")
        icon = None
        if self._icon_path is not None and self._icon_path.is_file():
            icon = _user32.LoadImageW(None, str(self._icon_path), _IMAGE_ICON, 0, 0,
                                      _LR_LOADFROMFILE | _LR_DEFAULTSIZE)
        if not icon:
            icon = _user32.LoadIconW(None, ctypes.c_void_p(_IDI_APPLICATION))
        self._hicon = icon
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = _TRAY_ICON_W
        nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        nid.uCallbackMessage = _TRAY_CALLBACK
        nid.hIcon = icon
        nid.szTip = self._tooltip
        if not _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)):
            raise OSError(f"Shell_NotifyIconW(NIM_ADD) failed (error {ctypes.get_last_error()})")
        self._nid = nid

    def _cleanup(self) -> None:
        if self._nid is not None:
            try:
                _shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(self._nid))
            except Exception:
                pass
            self._nid = None
        if self._hicon:
            try:
                _user32.DestroyIcon(self._hicon)
            except Exception:
                pass
            self._hicon = None
        hwnd = self._hwnd
        self._hwnd = None
        if hwnd:
            try:
                _user32.DestroyWindow(hwnd)
            except Exception:
                pass
        if self._class_registered:
            try:
                _user32.UnregisterClassW(self._class_name, _kernel32.GetModuleHandleW(None))
            except Exception:
                pass
            self._class_registered = False


_SINGLETON_HANDLE: Any = None


def _acquire_single_instance() -> bool:
    """Take the per-user named mutex; returns False if another copy holds it."""
    global _SINGLETON_HANDLE
    if os.name != "nt" or _SINGLETON_HANDLE is not None:
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        handle = k32.CreateMutexW(None, False, "Local\\EDShieldCallout_Singleton_v1")
        err = ctypes.get_last_error()
        if not handle:
            return True  # never block launch because the mutex API failed
        if err == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            return False
        _SINGLETON_HANDLE = (k32, handle)
        return True
    except Exception:
        return True


def _release_single_instance() -> None:
    global _SINGLETON_HANDLE
    if _SINGLETON_HANDLE is not None:
        k32, handle = _SINGLETON_HANDLE
        _SINGLETON_HANDLE = None
        try:
            k32.CloseHandle(handle)
        except Exception:
            pass


class HudOverlay:
    """Click-through, top-most layered window that mirrors the shield state."""

    def __init__(self, cfg: "AppConfig", *, log_info=None, log_warn=None, on_moved=None):
        self._cfg = cfg
        self._log_info = log_info or (lambda _m: None)
        self._log_warn = log_warn or (lambda _m: None)
        self._on_moved = on_moved
        self._toast_seconds = cfg.hud_toast_seconds
        self._show_hull = cfg.hud_show_hull
        self._opacity = cfg.hud_opacity
        self._scale = cfg.hud_scale
        self._position = cfg.hud_position
        self._free_x = cfg.hud_x
        self._free_y = cfg.hud_y
        self._anchor = cfg.hud_anchor
        self._margin_x = cfg.hud_margin_x
        self._margin_y = cfg.hud_margin_y
        self._hide_unfocused = cfg.hud_hide_when_unfocused
        ticks = tuple(t for t in cfg.thresholds if t >= 10.0)
        if not ticks:
            ticks = tuple(cfg.thresholds[:4])
        self._state = HudSnapshot(ticks=ticks, hull_thresholds=tuple(cfg.hull_thresholds),
                                  poll_hz=cfg.poll_hz)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._error = ""
        self._game_pid: int | None = None
        self._hwnd = None
        self._visible = False
        self._class_name = ""
        self._class_registered = False
        self._wndproc = None
        self._w = 0
        self._h = 0
        self._x = 0
        self._y = 0
        self._screen_dc = None
        self._mem_dc = None
        self._hbmp = None
        self._bits = None
        # -- move mode (drag the panel around; set on the HUD thread) --------
        self._ex_style = 0
        self._want_move = False
        self._want_reset = False
        self._move_mode = False
        self._dragging = False
        self._drag_dx = 0
        self._drag_dy = 0
        self._move_dirty = False
        self._move_cursor = None
        self.move_finished = threading.Event()

    # -- public API (main thread) -------------------------------------------
    def start(self) -> bool:
        if os.name != "nt":
            self._log_warn("HUD overlay is only supported on Windows.")
            return False
        if not _PIL_AVAILABLE:
            self._log_warn("HUD overlay needs Pillow (bundled in tts/pylibs); continuing without it.")
            return False
        self._thread = threading.Thread(target=self._thread_main, name="ed-hud", daemon=True)
        self._thread.start()
        if not self._ready.wait(4.0):
            self._log_warn("HUD overlay timed out while starting.")
            return False
        if self._error:
            self._log_warn(f"HUD overlay failed to start: {self._error}")
            return False
        return True

    def update(self, sample: ShieldSample, state: ThresholdState,
               live: LiveStatus | None) -> None:
        pct = max(0.0, min(100.0, sample.ratio * 100.0))
        shields_up = None
        if live is not None and time.monotonic() - live.received_at <= ShieldMemoryReader.STATUS_STALE_S:
            shields_up = live.shields_up
        offline = pct <= 0.05 or (shields_up is False and pct <= 0.5)
        with self._lock:
            s = self._state
            s.mode = "live"
            s.ratio = sample.ratio
            s.hull_ratio = sample.hull_ratio
            s.hull_thresholds = state.hull_thresholds
            if (s.hull_hot is not None and sample.hull_ratio is not None
                    and sample.hull_ratio * 100.0 > s.hull_hot + state.rearm_band):
                # Clear the red hull highlight only once the threshold has
                # actually re-armed (confirmed), so one repair spike inside
                # the noise band does not dismiss it early.
                hot_key = round(float(s.hull_hot), 2)
                if state.hull_armed.get(hot_key, True):
                    s.hull_hot = None
            s.shield_max_mj = sample.shield_max_mj
            s.shields_up = shields_up
            s.armed_text = state.armed_text()
            s.restore_text = state.recovery_armed_text() if state.recovery_thresholds else ""
            s.warning = pct <= 25.0
            s.offline = offline

    @staticmethod
    def _toast_priority(kind: str, threshold: float | None,
                        hull_threshold: float | None, category: str | None) -> int:
        if category in ANNOUNCE_PRIORITY:
            return ANNOUNCE_PRIORITY[category]
        if kind == "recovery":
            return ANNOUNCE_PRIORITY[ANNOUNCE_SHIELD_RECOVERY]
        if kind == "hull":
            t = 100.0 if hull_threshold is None else float(hull_threshold)
            return ANNOUNCE_PRIORITY[ANNOUNCE_CRITICAL_HULL if t <= 50.0
                                     else ANNOUNCE_HULL_WARNING]
        t = 100.0 if threshold is None else float(threshold)
        if t <= 0.005:
            return ANNOUNCE_PRIORITY[ANNOUNCE_CRITICAL_OFFLINE]
        return ANNOUNCE_PRIORITY[ANNOUNCE_SHIELD_WARNING]

    @staticmethod
    def _clear_alert_fields_locked(s: HudSnapshot) -> None:
        s.toast_text = ""
        s.toast_kind = ""
        s.toast_priority = 0
        s.toast_started = 0.0
        s.toast_until = 0.0
        s.hot_threshold = None
        s.hull_hot = None

    def toast(self, text: str, kind: str, threshold: float | None = None,
              hull_threshold: float | None = None, *,
              category: str | None = None) -> None:
        now = time.monotonic()
        priority = self._toast_priority(kind, threshold, hull_threshold, category)
        with self._lock:
            s = self._state
            # The crossed-threshold indicators are independent of which toast
            # wins the banner: a lower-priority hull alert still lights its red
            # tick (and a shield warning its tick) even while a more important
            # toast stays on screen.
            if threshold is not None:
                s.hot_threshold = threshold
            if hull_threshold is not None:
                s.hull_hot = hull_threshold
            active = bool(s.toast_text) and now < s.toast_until
            if active and priority < s.toast_priority:
                # Keep the more important toast on screen unchanged.
                return
            s.toast_text = text
            s.toast_kind = kind
            s.toast_priority = priority
            s.toast_started = now
            s.toast_until = now + self._toast_seconds

    def clear_combat_alerts(self) -> None:
        """Drop a visible alert toast and threshold highlights without leaving live mode.

        Used on a confirmed ship/session change: the next update() repaints the
        fresh ship's own state."""
        with self._lock:
            self._clear_alert_fields_locked(self._state)

    def set_searching(self) -> None:
        with self._lock:
            s = self._state
            if (s.mode == "searching" and not s.toast_text and not s.toast_priority
                    and s.hot_threshold is None and s.hull_hot is None):
                return
            s.mode = "searching"
            s.ratio = 0.0
            s.hull_ratio = None
            s.shield_max_mj = None
            s.shields_up = None
            s.offline = False
            s.warning = False
            s.armed_text = ""
            s.restore_text = ""
            self._clear_alert_fields_locked(s)

    def set_game_pid(self, pid: int | None) -> None:
        self._game_pid = pid

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    @property
    def error(self) -> str:
        """Non-empty when the HUD thread stopped because of an error."""
        return self._error

    def begin_move(self) -> None:
        """Enter move mode: the panel becomes draggable (left drag, right-click locks)."""
        with self._lock:
            self._want_move = True

    def end_move(self) -> None:
        """Leave move mode and go back to click-through."""
        with self._lock:
            self._want_move = False

    def toggle_move(self) -> None:
        with self._lock:
            self._want_move = not self._want_move

    def is_moving(self) -> bool:
        return self._move_mode

    def reset_position(self) -> None:
        """Snap the panel back to its configured corner (hud.anchor / margins) and lock."""
        with self._lock:
            self._want_reset = True
            self._want_move = False

    # -- HUD thread ----------------------------------------------------------
    def _snapshot(self) -> HudSnapshot:
        with self._lock:
            s = self._state
            return HudSnapshot(
                mode=s.mode, ratio=s.ratio, hull_ratio=s.hull_ratio,
                shield_max_mj=s.shield_max_mj, shields_up=s.shields_up,
                armed_text=s.armed_text, restore_text=s.restore_text,
                warning=s.warning, offline=s.offline, toast_text=s.toast_text,
                toast_kind=s.toast_kind, toast_started=s.toast_started,
                toast_until=s.toast_until, toast_priority=s.toast_priority,
                hot_threshold=s.hot_threshold, ticks=s.ticks,
                hull_thresholds=s.hull_thresholds, hull_hot=s.hull_hot,
                poll_hz=s.poll_hz,
            )

    def _thread_main(self) -> None:
        try:
            self._create_window()
        except Exception as exc:
            self._error = str(exc) or exc.__class__.__name__
            self._ready.set()
            self._destroy_window()
            return
        self._ready.set()
        msg = wintypes.MSG()
        last_key: Any = None
        try:
            while not self._stop.is_set():
                while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_REMOVE):
                    if msg.message == _WM_QUIT:
                        self._stop.set()
                        break
                    _user32.TranslateMessage(ctypes.byref(msg))
                    _user32.DispatchMessageW(ctypes.byref(msg))
                if self._stop.is_set():
                    break
                with self._lock:
                    want_move = self._want_move
                    want_reset = self._want_reset
                    self._want_reset = False
                if want_reset:
                    self._apply_reset_position()
                if want_move != self._move_mode:
                    self._set_move_mode(want_move)
                snap = self._snapshot()
                now = time.monotonic()
                want_visible = True
                if self._hide_unfocused and not self._move_mode:
                    pid = self._game_pid
                    want_visible = pid is not None and _foreground_pid() == pid
                if want_visible != self._visible:
                    _user32.ShowWindow(self._hwnd, _SW_SHOWNOACTIVATE if want_visible else _SW_HIDE)
                    self._visible = want_visible
                if want_visible:
                    toast_active = bool(snap.toast_text) and now < snap.toast_until
                    progress = int((snap.toast_until - now) * 20) if toast_active else 0
                    key = (snap.mode, round(snap.ratio, 4), snap.hull_ratio, snap.shield_max_mj,
                           snap.shields_up, snap.armed_text, snap.restore_text, snap.warning,
                           snap.offline, snap.toast_text, snap.toast_kind, toast_active,
                           snap.toast_priority, progress, snap.hot_threshold, snap.hull_hot,
                           self._move_mode, self._x, self._y)
                    if key != last_key:
                        img = render_hud(snap, now, show_hull=self._show_hull,
                                         toast_seconds=self._toast_seconds,
                                         opacity=self._opacity, scale=self._scale,
                                         move_hint=self._move_mode)
                        self._present(img)
                        last_key = key
                time.sleep(0.016)
        except Exception as exc:  # keep the voice loop alive no matter what
            self._error = str(exc) or exc.__class__.__name__
        finally:
            self._destroy_window()

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == _WM_NCHITTEST:
            return _HTCLIENT if self._move_mode else _HTTRANSPARENT
        if msg == _WM_MOUSEACTIVATE:
            if self._move_mode:
                return _MA_NOACTIVATE
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        if msg == _WM_SETCURSOR:
            if self._move_mode and (int(lparam) & 0xFFFF) == _HTCLIENT:
                if self._move_cursor:
                    _user32.SetCursor(self._move_cursor)
                return 1
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        if msg == _WM_LBUTTONDOWN and self._move_mode:
            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            self._drag_dx = int(pt.x) - self._x
            self._drag_dy = int(pt.y) - self._y
            self._dragging = True
            _user32.SetCapture(hwnd)
            return 0
        if msg == _WM_MOUSEMOVE and self._dragging:
            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            nx, ny = clamp_hud_position(int(pt.x) - self._drag_dx, int(pt.y) - self._drag_dy,
                                        self._w, self._h, *_virtual_screen_rect())
            if (nx, ny) != (self._x, self._y):
                self._x, self._y = nx, ny
                self._move_dirty = True
            return 0
        if msg == _WM_LBUTTONUP and self._dragging:
            self._dragging = False
            _user32.ReleaseCapture()
            self._commit_position()
            return 0
        if msg == _WM_CAPTURECHANGED:
            if self._dragging:
                self._dragging = False
                self._commit_position()
            return 0
        if msg == _WM_RBUTTONUP and self._move_mode:
            with self._lock:
                self._want_move = False
            self._set_move_mode(False)
            return 0
        if msg == _WM_ERASEBKGND:
            return 1
        if msg == _WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -- move mode (all on the HUD thread) -----------------------------------
    def _set_move_mode(self, on: bool) -> None:
        if on == self._move_mode:
            return
        self._move_mode = on
        if on:
            self.move_finished.clear()
            self._ex_style &= ~_WS_EX_TRANSPARENT
        else:
            self._ex_style |= _WS_EX_TRANSPARENT
            if self._dragging:
                self._dragging = False
                _user32.ReleaseCapture()
            self._commit_position()
            self.move_finished.set()
        if self._hwnd:
            _user32.SetWindowLongPtrW(self._hwnd, _GWL_EXSTYLE, self._ex_style)
            _user32.SetWindowPos(self._hwnd, None, 0, 0, 0, 0,
                                 _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOZORDER
                                 | _SWP_NOACTIVATE | _SWP_FRAMECHANGED)

    def _commit_position(self) -> None:
        if not self._move_dirty:
            return
        self._move_dirty = False
        self._position = "free"
        self._free_x, self._free_y = self._x, self._y
        if self._on_moved is not None:
            try:
                self._on_moved(self._x, self._y)
            except Exception as exc:  # saving must never kill the HUD thread
                self._log_warn(f"Could not save HUD position: {exc}")

    def _apply_reset_position(self) -> None:
        self._position = "anchor"
        self._move_dirty = False
        sw = _user32.GetSystemMetrics(0)
        sh = _user32.GetSystemMetrics(1)
        self._x, self._y = anchor_hud_position(self._anchor, self._margin_x, self._margin_y,
                                               self._w, self._h, sw, sh)
        if self._dragging:
            self._dragging = False
            _user32.ReleaseCapture()

    def _create_window(self) -> None:
        _enable_dpi_awareness()
        hinst = _kernel32.GetModuleHandleW(None)
        self._class_name = f"EDShieldCalloutHud{os.getpid()}_{id(self)}"
        self._wndproc = _WNDPROC(self._on_message)
        wc = _WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._wndproc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        if not _user32.RegisterClassW(ctypes.byref(wc)):
            raise OSError(f"RegisterClassW failed (error {ctypes.get_last_error()})")
        self._class_registered = True

        panel_h = HUD_PANEL_H_HULL if self._show_hull else HUD_PANEL_H_NO_HULL
        total_h = HUD_TOAST_H + HUD_GAP + panel_h
        self._w = max(1, int(round(HUD_W * self._scale)))
        self._h = max(1, int(round(total_h * self._scale)))
        sw = _user32.GetSystemMetrics(0)
        sh = _user32.GetSystemMetrics(1)
        if self._position == "free":
            self._x, self._y = clamp_hud_position(self._free_x, self._free_y, self._w, self._h,
                                                  *_virtual_screen_rect())
        else:
            self._x, self._y = anchor_hud_position(self._anchor, self._margin_x, self._margin_y,
                                                   self._w, self._h, sw, sh)

        self._ex_style = (_WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW
                          | _WS_EX_NOACTIVATE | _WS_EX_TOPMOST)
        self._move_cursor = _user32.LoadCursorW(None, ctypes.c_void_p(_IDC_SIZEALL))
        hwnd = _user32.CreateWindowExW(self._ex_style, self._class_name, "ED Shield Callout HUD", _WS_POPUP,
                                       self._x, self._y, self._w, self._h,
                                       None, None, hinst, None)
        if not hwnd:
            raise OSError(f"CreateWindowExW failed (error {ctypes.get_last_error()})")
        self._hwnd = hwnd

        self._screen_dc = _user32.GetDC(None)
        self._mem_dc = _gdi32.CreateCompatibleDC(self._screen_dc)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self._w
        bmi.bmiHeader.biHeight = -self._h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        self._bits = ctypes.c_void_p()
        self._hbmp = _gdi32.CreateDIBSection(self._mem_dc, ctypes.byref(bmi), 0,
                                             ctypes.byref(self._bits), None, 0)
        if not self._hbmp or not self._bits:
            raise OSError(f"CreateDIBSection failed (error {ctypes.get_last_error()})")
        _gdi32.SelectObject(self._mem_dc, self._hbmp)
        _user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
        _user32.SetWindowPos(hwnd, _HWND_TOPMOST, self._x, self._y, self._w, self._h,
                             _SWP_NOACTIVATE | _SWP_SHOWWINDOW)
        self._visible = True

    def _present(self, img) -> None:
        if img.size != (self._w, self._h):
            img = img.resize((self._w, self._h), Image.LANCZOS)
        r, g, b, a = img.split()
        r = ImageChops.multiply(r, a)
        g = ImageChops.multiply(g, a)
        b = ImageChops.multiply(b, a)
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()
        ctypes.memmove(self._bits, data, len(data))
        pt_dst = wintypes.POINT(self._x, self._y)
        size = wintypes.SIZE(self._w, self._h)
        src_pt = wintypes.POINT(0, 0)
        blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
        ok = _user32.UpdateLayeredWindow(self._hwnd, self._screen_dc, ctypes.byref(pt_dst),
                                         ctypes.byref(size), self._mem_dc, ctypes.byref(src_pt),
                                         0, ctypes.byref(blend), _ULW_ALPHA)
        if not ok:
            raise OSError(f"UpdateLayeredWindow failed (error {ctypes.get_last_error()})")

    def _destroy_window(self) -> None:
        if self._dragging:
            self._dragging = False
            try:
                _user32.ReleaseCapture()
            except Exception:
                pass
        if self._hwnd:
            _user32.DestroyWindow(self._hwnd)
            self._hwnd = None
        if self._hbmp:
            _gdi32.DeleteObject(self._hbmp)
            self._hbmp = None
        if self._mem_dc:
            _gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = None
        if self._screen_dc:
            _user32.ReleaseDC(None, self._screen_dc)
            self._screen_dc = None
        if self._class_registered:
            _user32.UnregisterClassW(self._class_name, _kernel32.GetModuleHandleW(None))
            self._class_registered = False


def _phrase_threshold(state: ThresholdState, phrase: str, recovery: bool) -> float | None:
    """Find which threshold produced a phrase (for the HUD tick highlight)."""
    if recovery:
        for r in sorted(state.recovery_thresholds):
            if state.recovery_phrase_for(r) == phrase:
                return r
    else:
        for t in sorted(state.thresholds):
            if state.phrase_for(t) == phrase:
                return t
    return None


def _hull_phrase_threshold(state: ThresholdState, phrase: str) -> float | None:
    """Find which hull threshold produced a phrase (for the HUD hull tick highlight)."""
    for t in sorted(state.hull_thresholds):
        if state.hull_phrase_for(t) == phrase:
            return t
    return None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_THRESHOLDS: tuple[float, ...] = (
    90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0,
)
DEFAULT_PHRASES: dict[str, str] = {
    "90": "Shields are at 90 percent",
    "80": "Shields are at 80 percent",
    "70": "Shields are at 70 percent",
    "60": "Shields are at 60 percent",
    "50": "Shields are at 50 percent",
    "40": "Shields are at 40 percent",
    "30": "Shields are at 30 percent",
    "20": "Shields are at 20 percent",
    "10": "Shields are at 10 percent",
}
DEFAULT_RECOVERY_THRESHOLDS: tuple[float, ...] = (25.0, 50.0, 75.0, 100.0)
DEFAULT_RECOVERY_PHRASES: dict[str, str] = {
    "100": "Shields fully restored.",
}
DEFAULT_HULL_THRESHOLDS: tuple[float, ...] = (
    90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0,
)
DEFAULT_HULL_PHRASE = "Hull is at {pct} percent"
DEFAULT_HULL_PHRASES: dict[str, str] = {}

DEFAULT_CONFIG: dict[str, Any] = {
    "thresholds": list(DEFAULT_THRESHOLDS),
    "phrases": dict(DEFAULT_PHRASES),
    "phrase": "Shields are at {pct} percent",
    "recovery_thresholds": list(DEFAULT_RECOVERY_THRESHOLDS),
    "recovery_phrase": "Shields restored to {pct} percent.",
    "recovery_phrases": dict(DEFAULT_RECOVERY_PHRASES),
    "rearm_band": 2.0,
    "confirm_samples": 2,
    "poll_hz": 20.0,
    "announce_down": False,
    "down_phrase": "Shields down",
    "down_epsilon": 0.5,
    "hull_thresholds": list(DEFAULT_HULL_THRESHOLDS),
    "hull_phrase": DEFAULT_HULL_PHRASE,
    "hull_phrases": dict(DEFAULT_HULL_PHRASES),
    "fuel_check_interval_s": 0.5,
    "journal_dir": "",
    "log_file": "",
    "tts": {
        "enabled": True,
        "engine": "kokoro",
        "voice": "af_bella",
        "dir": "tts",
        "rate": 0,
        "volume": 100,
        "drop_stale": True,
    },
    "display": {"status_line": True, "status_interval_s": 5.0},
    "hud": {
        "enabled": True,
        "position": "anchor",
        "x": 0,
        "y": 0,
        "anchor": "bottom-left",
        "margin_x": 118,
        "margin_y": 300,
        "scale": 1.0,
        "opacity": 0.95,
        "show_hull": True,
        "toast_seconds": 2.5,
        "hide_when_unfocused": True,
    },
}


class ConfigError(ValueError):
    pass


@dataclass
class AppConfig:
    thresholds: tuple[float, ...]
    phrases: dict[float, str]
    rearm_band: float
    confirm_samples: int
    poll_hz: float
    phrase: str
    recovery_thresholds: tuple[float, ...]
    recovery_phrase: str
    recovery_phrases: dict[float, str]
    announce_down: bool
    down_phrase: str
    down_epsilon: float
    hull_thresholds: tuple[float, ...]
    hull_phrase: str
    hull_phrases: dict[float, str]
    fuel_check_interval_s: float
    journal_dir: Path | None
    log_file: Path | None
    tts_enabled: bool
    tts_engine: str
    tts_voice: str
    tts_dir: Path
    tts_rate: int
    tts_volume: int
    tts_drop_stale: bool
    status_line: bool
    status_interval_s: float
    hud_enabled: bool
    hud_position: str
    hud_x: int
    hud_y: int
    hud_anchor: str
    hud_margin_x: int
    hud_margin_y: int
    hud_scale: float
    hud_opacity: float
    hud_show_hull: bool
    hud_toast_seconds: float
    hud_hide_when_unfocused: bool


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _cfg_number(raw: dict[str, Any], key: str, lo: float, hi: float) -> float:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"'{key}' must be a number")
    value = float(value)
    if not (math.isfinite(value) and lo <= value <= hi):
        raise ConfigError(f"'{key}' must be between {lo} and {hi} (got {value})")
    return value


def _cfg_int(raw: dict[str, Any], key: str, lo: int, hi: int) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"'{key}' must be an integer")
    if isinstance(value, float) and not math.isfinite(value):
        raise ConfigError(f"'{key}' must be an integer")
    if int(value) != value:
        raise ConfigError(f"'{key}' must be an integer")
    value = int(value)
    if not (lo <= value <= hi):
        raise ConfigError(f"'{key}' must be between {lo} and {hi} (got {value})")
    return value


def _cfg_bool(raw: dict[str, Any], key: str) -> bool:
    value = raw.get(key)
    if not isinstance(value, bool):
        raise ConfigError(f"'{key}' must be true or false")
    return value


def _cfg_str(raw: dict[str, Any], key: str, *, allow_empty: bool = True) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise ConfigError(f"'{key}' must be a string")
    if not allow_empty and not value.strip():
        raise ConfigError(f"'{key}' must not be empty")
    return value


def parse_thresholds_text(text: str) -> list[float]:
    out: list[float] = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(float(part))
        except ValueError as exc:
            raise ConfigError(f"invalid threshold value '{part}'") from exc
    if not out:
        raise ConfigError("no thresholds given")
    return out


def _parse_threshold_list(raw: Any, key: str, lo: float, hi: float, *,
                          allow_empty: bool) -> tuple[float, ...]:
    if not isinstance(raw, list) or (not raw and not allow_empty):
        example = "[90, 80, 70]" if not allow_empty else "[]"
        raise ConfigError(f"'{key}' must be a {'list' if allow_empty else 'non-empty list'} "
                          f"of percentages, e.g. {example}")
    out: list[float] = []
    for t in raw:
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            raise ConfigError(f"'{key}' entries must be numbers")
        tf = float(t)
        if not (math.isfinite(tf) and lo <= tf <= hi):
            raise ConfigError(f"'{key}': threshold {fmt_pct(tf)} is outside the "
                              f"{fmt_pct(lo)}..{fmt_pct(hi)} percent range")
        out.append(round(tf, 2))
    return tuple(sorted(set(out), reverse=True))


def _parse_phrase_map(raw: Any, key: str) -> dict[float, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"'{key}' must be an object mapping percentage -> phrase, "
                          'e.g. {"80": "Shields are at 80 percent"}')
    out: dict[float, str] = {}
    for k, v in raw.items():
        try:
            kf = float(k)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"'{key}': invalid percentage key {k!r}") from exc
        if not (math.isfinite(kf) and 0.0 <= kf <= 100.0):
            raise ConfigError(f"'{key}': key {k!r} is outside the 0..100 percent range")
        if not isinstance(v, str) or not v.strip():
            raise ConfigError(f"'{key}'[{k!r}] must be a non-empty phrase string")
        try:
            v.format(pct=fmt_pct(kf))
        except (KeyError, IndexError, ValueError) as exc:
            raise ConfigError(f"'{key}'[{k!r}] has invalid format placeholders: {exc}") from exc
        out[round(kf, 2)] = v.strip()
    return out


def validate_config(raw: dict[str, Any]) -> AppConfig:
    thresholds_t = _parse_threshold_list(raw.get("thresholds"), "thresholds", 0.0, 99.0,
                                         allow_empty=False)
    phrases = _parse_phrase_map(raw.get("phrases"), "phrases")
    recovery_thresholds_t = _parse_threshold_list(raw.get("recovery_thresholds"),
                                                  "recovery_thresholds", 0.0, 100.0,
                                                  allow_empty=True)
    recovery_phrases = _parse_phrase_map(raw.get("recovery_phrases"), "recovery_phrases")
    hull_thresholds_t = _parse_threshold_list(raw.get("hull_thresholds"), "hull_thresholds",
                                              0.0, 99.0, allow_empty=True)
    hull_phrases = _parse_phrase_map(raw.get("hull_phrases"), "hull_phrases")

    tts = raw.get("tts")
    display = raw.get("display")
    hud = raw.get("hud")
    if not isinstance(tts, dict):
        raise ConfigError("'tts' must be an object")
    if not isinstance(display, dict):
        raise ConfigError("'display' must be an object")
    if not isinstance(hud, dict):
        raise ConfigError("'hud' must be an object")
    hud_anchor = _cfg_str(hud, "anchor").strip().lower()
    if hud_anchor not in ("bottom-left", "top-left", "bottom-right", "top-right"):
        raise ConfigError("'hud.anchor' must be one of: bottom-left, top-left, bottom-right, top-right")
    hud_position = _cfg_str(hud, "position").strip().lower()
    if hud_position not in ("anchor", "free"):
        raise ConfigError("'hud.position' must be \"anchor\" (use hud.anchor + margins) "
                          "or \"free\" (use hud.x / hud.y)")

    phrase = _cfg_str(raw, "phrase", allow_empty=False)
    try:
        phrase.format(pct="75")
    except (KeyError, IndexError, ValueError) as exc:
        raise ConfigError(f"'phrase' has invalid format placeholders: {exc}") from exc
    recovery_phrase = _cfg_str(raw, "recovery_phrase", allow_empty=False)
    try:
        recovery_phrase.format(pct="50")
    except (KeyError, IndexError, ValueError) as exc:
        raise ConfigError(f"'recovery_phrase' has invalid format placeholders: {exc}") from exc
    down_phrase = _cfg_str(raw, "down_phrase", allow_empty=False)
    hull_phrase = _cfg_str(raw, "hull_phrase", allow_empty=False)
    try:
        hull_phrase.format(pct="50")
    except (KeyError, IndexError, ValueError) as exc:
        raise ConfigError(f"'hull_phrase' has invalid format placeholders: {exc}") from exc

    journal_dir_raw = _cfg_str(raw, "journal_dir")
    log_file_raw = _cfg_str(raw, "log_file")
    tts_engine = _cfg_str(tts, "engine").strip().lower()
    if tts_engine not in ("kokoro", "piper", "sapi"):
        raise ConfigError("'tts.engine' must be \"kokoro\" (default, open source), "
                          "\"piper\" (open source) or \"sapi\" (legacy Windows SAPI)")
    tts_voice = _cfg_str(tts, "voice").strip()
    if tts_engine == "kokoro" and not tts_voice:
        raise ConfigError("'tts.voice' must name a Kokoro voice (see --list-voices), e.g. \"af_bella\"")
    if tts_engine == "piper" and not tts_voice:
        raise ConfigError("'tts.voice' must name a Piper voice (see --list-voices), e.g. \"en_US-ljspeech-high\"")
    tts_dir_raw = _cfg_str(tts, "dir").strip()
    if not tts_dir_raw:
        raise ConfigError("'tts.dir' must not be empty (default: \"tts\")")

    return AppConfig(
        thresholds=thresholds_t,
        phrases=phrases,
        rearm_band=_cfg_number(raw, "rearm_band", 0.0, 25.0),
        confirm_samples=_cfg_int(raw, "confirm_samples", 1, 50),
        poll_hz=_cfg_number(raw, "poll_hz", 1.0, 100.0),
        phrase=phrase,
        recovery_thresholds=recovery_thresholds_t,
        recovery_phrase=recovery_phrase,
        recovery_phrases=recovery_phrases,
        announce_down=_cfg_bool(raw, "announce_down"),
        down_phrase=down_phrase,
        down_epsilon=_cfg_number(raw, "down_epsilon", 0.0, 5.0),
        hull_thresholds=hull_thresholds_t,
        hull_phrase=hull_phrase,
        hull_phrases=hull_phrases,
        fuel_check_interval_s=_cfg_number(raw, "fuel_check_interval_s", 0.1, 10.0),
        journal_dir=Path(journal_dir_raw).expanduser() if journal_dir_raw.strip() else None,
        log_file=Path(log_file_raw).expanduser() if log_file_raw.strip() else None,
        tts_enabled=_cfg_bool(tts, "enabled"),
        tts_engine=tts_engine,
        tts_voice=tts_voice,
        tts_dir=Path(tts_dir_raw).expanduser(),
        tts_rate=_cfg_int(tts, "rate", -10, 10),
        tts_volume=_cfg_int(tts, "volume", 0, 100),
        tts_drop_stale=_cfg_bool(tts, "drop_stale"),
        status_line=_cfg_bool(display, "status_line"),
        status_interval_s=_cfg_number(display, "status_interval_s", 0.5, 600.0),
        hud_enabled=_cfg_bool(hud, "enabled"),
        hud_position=hud_position,
        hud_x=_cfg_int(hud, "x", -20000, 20000),
        hud_y=_cfg_int(hud, "y", -20000, 20000),
        hud_anchor=hud_anchor,
        hud_margin_x=_cfg_int(hud, "margin_x", 0, 20000),
        hud_margin_y=_cfg_int(hud, "margin_y", 0, 20000),
        hud_scale=_cfg_number(hud, "scale", 0.5, 3.0),
        hud_opacity=_cfg_number(hud, "opacity", 0.1, 1.0),
        hud_show_hull=_cfg_bool(hud, "show_hull"),
        hud_toast_seconds=_cfg_number(hud, "toast_seconds", 0.5, 15.0),
        hud_hide_when_unfocused=_cfg_bool(hud, "hide_when_unfocused"),
    )


def make_state(cfg: AppConfig) -> ThresholdState:
    """Build the threshold state machine from the validated configuration."""
    return ThresholdState(
        thresholds=cfg.thresholds,
        rearm_band=cfg.rearm_band,
        confirm_samples=cfg.confirm_samples,
        phrase=cfg.phrase,
        phrases=cfg.phrases,
        recovery_thresholds=cfg.recovery_thresholds,
        recovery_phrase=cfg.recovery_phrase,
        recovery_phrases=cfg.recovery_phrases,
        announce_down=cfg.announce_down,
        down_phrase=cfg.down_phrase,
        down_epsilon=cfg.down_epsilon,
        hull_thresholds=cfg.hull_thresholds,
        hull_phrase=cfg.hull_phrase,
        hull_phrases=cfg.hull_phrases,
    )


def describe_cfg(cfg: AppConfig) -> str:
    parts = [f"thresholds: {_compact_thresholds(list(cfg.thresholds))}%"]
    if cfg.hull_thresholds:
        parts.append(f"hull: {_compact_thresholds(list(cfg.hull_thresholds))}%")
    if cfg.recovery_thresholds:
        parts.append(f"restore: {_compact_thresholds(list(cfg.recovery_thresholds))}%")
    parts.append(f"re-arm band: {fmt_pct(cfg.rearm_band)}%")
    parts.append(f"confirm: {cfg.confirm_samples} sample(s)")
    return " - ".join(parts)


def load_config(args: argparse.Namespace) -> AppConfig:
    raw: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
    path: Path | None = None
    if getattr(args, "config", None):
        path = Path(args.config)
        if not path.exists():
            raise ConfigError(f"config file not found: {path}")
    elif DEFAULT_CONFIG_PATH.exists():
        path = DEFAULT_CONFIG_PATH
    if path is not None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"could not read {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"{path}: top level must be a JSON object")
        raw = _deep_merge(raw, data)
    if getattr(args, "thresholds", None) is not None:
        raw["thresholds"] = parse_thresholds_text(args.thresholds)
    if getattr(args, "confirm_samples", None) is not None:
        raw["confirm_samples"] = args.confirm_samples
    if getattr(args, "no_tts", False):
        if isinstance(raw.get("tts"), dict):
            raw["tts"]["enabled"] = False
    if getattr(args, "hud", False) or getattr(args, "hud_preview", False) \
            or getattr(args, "move_hud", False):
        if isinstance(raw.get("hud"), dict):
            raw["hud"]["enabled"] = True
    if getattr(args, "no_hud", False):
        if isinstance(raw.get("hud"), dict):
            raw["hud"]["enabled"] = False
    if getattr(args, "log_file", None):
        raw["log_file"] = args.log_file
    cfg = validate_config(raw)
    query = getattr(args, "voice", None)
    if query:
        try:
            voice, engine = resolve_voice_for_config(cfg, query)
        except ValueError as exc:
            raise ConfigError(f"--voice: {exc}") from exc
        cfg = replace(cfg, tts_voice=voice, tts_engine=engine)
    return cfg


def config_path_for_args(args: argparse.Namespace) -> Path:
    """The config file a run uses (``--config`` or config.json next to the script)."""
    configured = getattr(args, "config", None)
    return Path(configured) if configured else DEFAULT_CONFIG_PATH


def _read_tts_settings(path: Path) -> tuple[str, str] | None:
    """Return (voice, engine) from a config file, or None if it cannot be read."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tts = data.get("tts") if isinstance(data, dict) else None
    if isinstance(tts, dict) and isinstance(tts.get("voice"), str) and isinstance(tts.get("engine"), str):
        return tts["voice"], tts["engine"]
    return None


def _patch_tts_json(text: str, voice: str, engine: str) -> str | None:
    """Minimal in-place JSON edit of tts.voice / tts.engine (keeps the rest byte-identical).

    Returns None when the layout is not the expected simple object, so the caller
    falls back to a full rewrite."""
    m = re.search(r'("tts"\s*:\s*\{)(.*?)(\})', text, re.S)
    if not m:
        return None
    head, body, tail = m.group(1), m.group(2), m.group(3)
    if not re.search(r'"voice"\s*:\s*"(?:[^"\\]|\\.)*"', body) or \
            not re.search(r'"engine"\s*:\s*"(?:[^"\\]|\\.)*"', body):
        return None
    body = re.sub(r'("voice"\s*:\s*)"(?:[^"\\]|\\.)*"',
                  lambda mm: mm.group(1) + json.dumps(voice), body, count=1)
    body = re.sub(r'("engine"\s*:\s*)"(?:[^"\\]|\\.)*"',
                  lambda mm: mm.group(1) + json.dumps(engine), body, count=1)
    return text[:m.start()] + head + body + tail + text[m.end():]


@contextmanager
def _config_write_lock(path: Path) -> Iterator[None]:
    """Serialize config edits across the HUD thread and separate picker processes."""
    # Lock a stable sidecar, since config.json itself gets atomically replaced.
    # Keep the sidecar so all writers continue to lock the same file.
    lock_path = path.with_name(f".{path.name}.edsc.lock")
    with lock_path.open("a+b") as lock:
        deadline = time.monotonic() + 5.0
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise ConfigError(f"timed out waiting to save {path}; another write is in progress") from exc
                time.sleep(0.02)
        yield  # Closing the handle releases the lock, including on errors.


def _save_config_fields(path: Path, section: str, values: dict[str, Any],
                        patch_text: Callable[..., str | None]) -> Path:
    """Read, validate and replace a config under the same cross-process lock."""
    path = Path(path)
    tmp: Path | None = None
    try:
        target = path.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with _config_write_lock(target):
            try:
                original = target.read_bytes().decode("utf-8")
            except FileNotFoundError:
                original = None
                data: dict[str, Any] = {}
            except (OSError, ValueError) as exc:
                raise ConfigError(f"could not read {path}: {exc}") from exc
            else:
                try:
                    data = json.loads(original)
                except ValueError as exc:
                    raise ConfigError(f"could not read {path}: {exc}") from exc
                if not isinstance(data, dict):
                    raise ConfigError(f"{path}: top level must be a JSON object")
            current = data.get(section)
            data[section] = {**(current if isinstance(current, dict) else {}), **values}
            merged = _deep_merge(json.loads(json.dumps(DEFAULT_CONFIG)), data)
            validate_config(merged)

            updated: str | None = None
            if original is None:
                data = merged  # spell out defaults for a new config
            else:
                updated = patch_text(original, **values)
                if updated is not None:
                    try:
                        if json.loads(updated) != data:
                            updated = None
                    except ValueError:
                        updated = None
            if updated is None:
                updated = json.dumps(data, indent=2) + "\n"
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                             dir=target.parent, prefix=f".{target.name}.",
                                             suffix=".tmp", delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(updated)
            os.replace(tmp, target)
            tmp = None
    except OSError as exc:
        raise ConfigError(f"could not write {path}: {exc}") from exc
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return path


def save_voice_to_config(path: Path, voice: str, engine: str) -> Path:
    """Persist tts.voice / tts.engine in a config file, preserving other settings."""
    return _save_config_fields(path, "tts", {"voice": voice, "engine": engine}, _patch_tts_json)


def _patch_hud_json(text: str, position: str, x: int, y: int) -> str | None:
    """Minimal in-place JSON edit of hud.position / hud.x / hud.y (keeps the rest byte-identical).

    Returns None when the hud block does not already have all three keys, so the
    caller falls back to a full rewrite."""
    m = re.search(r'("hud"\s*:\s*\{)(.*?)(\})', text, re.S)
    if not m:
        return None
    head, body, tail = m.group(1), m.group(2), m.group(3)
    for key in ("position", "x", "y"):
        if not re.search(r'"%s"\s*:' % key, body):
            return None
    body = re.sub(r'("position"\s*:\s*)"(?:[^"\\]|\\.)*"',
                  lambda mm: mm.group(1) + json.dumps(position), body, count=1)
    body = re.sub(r'("x"\s*:\s*)-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?',
                  lambda mm: mm.group(1) + str(int(x)), body, count=1)
    body = re.sub(r'("y"\s*:\s*)-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?',
                  lambda mm: mm.group(1) + str(int(y)), body, count=1)
    return text[:m.start()] + head + body + tail + text[m.end():]


def save_hud_position_to_config(path: Path, *, position: str, x: int = 0, y: int = 0) -> Path:
    """Persist the HUD position in a config file, preserving other settings."""
    if position not in ("anchor", "free"):
        raise ConfigError("'hud.position' must be \"anchor\" or \"free\"")
    for name, value in (("x", x), ("y", y)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or (isinstance(value, float) and not value.is_integer())):
            raise ConfigError(f"'hud.{name}' must be an integer")
    return _save_config_fields(path, "hud", {"position": position, "x": int(x), "y": int(y)},
                               _patch_hud_json)


# ---------------------------------------------------------------------------
# Live mode
# ---------------------------------------------------------------------------


def format_status_line(sample: ShieldSample, tracker: ShieldMemoryReader,
                       state: ThresholdState) -> str:
    parts = [f"Shields {sample.ratio * 100:.1f}%"]
    if sample.hull_ratio is not None:
        parts.append(f"Hull {sample.hull_ratio * 100:.1f}%")
    if sample.shield_max_mj is not None:
        parts.append(f"shield {sample.shield_max_mj:.0f} MJ")
    live = tracker.live_status
    if live is not None and time.monotonic() - live.received_at <= ShieldMemoryReader.STATUS_STALE_S:
        parts.append("ShieldsUp=" + ("yes" if live.shields_up else "no"))
        parts.append(f"fuel {live.fuel_main:.1f}/{live.fuel_reservoir:.2f}")
    parts.append("armed: " + state.armed_text())
    if state.hull_thresholds:
        parts.append("hull armed: " + state.hull_armed_text())
    if state.recovery_thresholds:
        parts.append("restore armed: " + state.recovery_armed_text())
    return " | ".join(parts)


def _console_python_exe() -> str:
    """Path to python.exe (not pythonw.exe) for console-interactive helpers."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidate = exe.with_name("python.exe")
        if candidate.is_file():
            return str(candidate)
    return str(exe)


def _picker_command(args: argparse.Namespace) -> list[str]:
    cmd = [_console_python_exe(), str(Path(__file__).resolve()), "--pick-voice"]
    if getattr(args, "config", None):
        cmd += ["--config", str(config_path_for_args(args).resolve())]
    return cmd


def _picker_env() -> dict[str, str]:
    env = dict(os.environ)
    env["ED_SHIELD_CONSOLE_HOLD"] = "1"  # keep the spawned console up so the result can be read
    return env


def _spawn_picker_console(args: argparse.Namespace) -> int:
    """Run ``--pick-voice`` in its own console window and wait for it (blocking helper)."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(_picker_command(args), creationflags=flags,
                            cwd=str(SCRIPT_DIR), env=_picker_env())
    return int(proc.wait())


class VoicePickerProcess:
    """Non-blocking launcher for the voice picker console (one instance at a time)."""

    def __init__(self, args: argparse.Namespace, *, popen: Any = None):
        self._args = args
        self._popen = popen or subprocess.Popen
        self._proc: Any = None

    @property
    def active(self) -> bool:
        return self._proc is not None

    def start(self) -> bool:
        """Launch the picker without waiting; False if one is already open."""
        if self._proc is not None:
            return False
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
        self._proc = self._popen(_picker_command(self._args), creationflags=flags,
                                 cwd=str(SCRIPT_DIR), env=_picker_env())
        return True

    def poll(self) -> int | None:
        """Return the exit code once when the picker has closed, else None."""
        proc = self._proc
        if proc is None:
            return None
        rc = proc.poll()
        if rc is None:
            return None
        self._proc = None
        return int(rc)

    def terminate(self) -> None:
        """Stop a picker that is still open (used on quit)."""
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass
        except OSError:
            pass


class SpeechEngineLoader:
    """Initializes a replacement TTS engine on a background thread.

    ``poll()`` is non-blocking: it returns True once the attempt finished;
    ``take_engine()`` then returns the ready engine (or None with ``error``
    set). The previous engine stays active until the caller swaps it in."""

    def __init__(self, cfg: AppConfig, *, log: Any = None,
                 phrases: list[str] | None = None, make_tts_fn: Any = None):
        self.cfg = cfg
        self._log = log or (lambda _msg: None)
        self._phrases = list(phrases or [])
        self._make_tts = make_tts_fn or make_tts
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._cancelled = False
        self._engine: Any = None
        self._ready_engine: Any = None
        self.error = ""
        self._thread = threading.Thread(target=self._run, name="tts-loader", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def poll(self) -> bool:
        return self._done.is_set()

    def take_engine(self) -> Any:
        with self._lock:
            eng = self._ready_engine
            self._ready_engine = None
            return eng

    def peek_engine(self) -> Any:
        """Look at the ready engine without taking ownership (None if not ready/failed)."""
        with self._lock:
            return self._ready_engine

    @staticmethod
    def _close_engine(eng: Any) -> None:
        if eng is not None:
            try:
                eng.close(drain=False)
            except Exception:
                pass

    def _run(self) -> None:
        engine: Any = None
        cancelled = False
        try:
            engine = self._make_tts(self.cfg, log=self._log)
            with self._lock:
                self._engine = engine
                cancelled = self._cancelled
            if cancelled:
                return
            ok = bool(engine.prewarm())
            with self._lock:
                cancelled = self._cancelled
            if not ok or cancelled:
                if not ok:
                    self.error = "speech engine did not start"
                return
            if self._phrases and hasattr(engine, "prerender"):
                engine.prerender(self._phrases)
            with self._lock:
                if self._cancelled:
                    cancelled = True
                else:
                    self._ready_engine = engine
                    self._engine = None
            if cancelled:
                return
            engine = None  # ownership transferred to _ready_engine
        except Exception as exc:
            self.error = str(exc) or exc.__class__.__name__
        finally:
            if engine is not None:
                self._close_engine(engine)
                with self._lock:
                    if self._engine is engine:
                        self._engine = None
            self._done.set()

    def cancel(self) -> None:
        """Abandon the attempt (shutdown): closes any engine already created."""
        with self._lock:
            self._cancelled = True
            engine = self._engine
            self._engine = None
            ready = self._ready_engine
            self._ready_engine = None
        self._close_engine(engine)
        if ready is not None and ready is not engine:
            self._close_engine(ready)
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)


def telemetry_freshness_timeout_s(poll_hz: float) -> float:
    """Seconds without a valid reading before the live UI stops showing it as live.

    About 1 s at the default 20 Hz; scales with slower configured poll rates so
    the normal gap between polls is never mistaken for stale telemetry."""
    return max(1.0, 3.0 / max(0.1, float(poll_hz)))


@dataclass
class TelemetryFreshness:
    """Tracks missing-poll gaps and decides when readings are stale."""

    timeout_s: float
    last_valid_at: float | None = None
    stale: bool = False
    last_gap_long: bool = False

    @classmethod
    def for_poll_rate(cls, poll_hz: float) -> "TelemetryFreshness":
        return cls(timeout_s=telemetry_freshness_timeout_s(poll_hz))

    def mark_valid(self, now: float) -> tuple[bool, float | None]:
        """Record a valid reading. Returns (recovered_from_stale, gap_seconds).

        ``last_gap_long`` is also set when the time since the previous valid
        reading reached the stale timeout even though no poll returned None
        (for example the loop itself was stalled)."""
        gap = None if self.last_valid_at is None else max(0.0, now - self.last_valid_at)
        self.last_gap_long = gap is not None and gap >= self.timeout_s
        recovered = self.stale
        self.last_valid_at = now
        self.stale = False
        return recovered, gap

    def check_missing(self, now: float) -> tuple[bool, float | None]:
        """Record a missing reading. Returns (just_became_stale, gap_seconds)."""
        if self.last_valid_at is None:
            return False, None
        gap = max(0.0, now - self.last_valid_at)
        if not self.stale and gap >= self.timeout_s:
            self.stale = True
            return True, gap
        return False, gap

    def reset(self) -> None:
        self.last_valid_at = None
        self.stale = False
        self.last_gap_long = False


def run_live(cfg: AppConfig, args: argparse.Namespace) -> int:
    windowless = _is_windowless()
    log_path = cfg.log_file
    if windowless and not log_path:
        log_path = str(SCRIPT_DIR / "ed_shield_callout.log")
    con = Console(verbose=args.verbose, quiet=args.quiet, log_path=log_path or None)
    con.info(f"{APP_NAME} {APP_VERSION} - {describe_cfg(cfg)}")

    state = make_state(cfg)
    tts: SapiTts | PiperTts | KokoroTts | None = None
    if cfg.tts_enabled:
        tts = make_tts(cfg, log=con.warn)
        if tts.prewarm():
            con.info(f"Speech ready ({tts_engine_label(cfg)}).")
            phrases = state.all_phrases()
            if phrases and hasattr(tts, "prerender"):
                tts.prerender(phrases)
                con.debug(f"Pre-rendering {len(phrases)} callouts in the background "
                          "(cached in tts/cache).")
        elif cfg.tts_engine == "sapi":
            con.warn("Windows SAPI speech did not start; announcements will print only.")
            tts.close(drain=False)
            tts = None
        else:
            problem = tts_startup_problem(cfg)
            if problem:
                con.warn(f"{cfg.tts_engine.capitalize()} speech did not start ({problem}); "
                         "announcements will print only.")
                con.warn("If this is a source checkout (for example a folder named ed-shield-callout-main), "
                         "it has no bundled TTS models. Get the ready-to-run zip from "
                         f"{APP_URL}/releases/latest instead.")
                if windowless:
                    _notify_async(_tts_startup_help(problem))
            else:
                con.warn(f"{cfg.tts_engine.capitalize()} speech did not start; announcements will print only. "
                         "Run --test-tts and --list-voices to check the setup.")
            tts.close(drain=False)
            tts = None
    else:
        con.info("Speech disabled; announcements will be printed only.")
    config_path = config_path_for_args(args)

    def _hud_moved(x: int, y: int) -> None:
        try:
            save_hud_position_to_config(config_path, position="free", x=x, y=y)
        except ConfigError as exc:
            con.warn(f"Could not save HUD position: {exc}")
            return
        con.info(f"HUD position saved: x={x}, y={y} ({config_path.name}).")

    hud: HudOverlay | None = None
    if cfg.hud_enabled:
        hud = HudOverlay(cfg, log_info=con.info, log_warn=con.warn, on_moved=_hud_moved)
        if hud.start():
            con.info("HUD overlay ready.")
        else:
            con.warn("HUD overlay could not start; continuing without it.")
            hud = None
    tray: TrayIcon | None = None
    want_tray = bool(getattr(args, "tray", False)
                     or (windowless and not getattr(args, "no_tray", False)))
    if want_tray and os.name == "nt":
        tray = TrayIcon(icon_path=SCRIPT_DIR / "ed_shield_callout.ico",
                        tooltip="ED Shield Callout - right-click for menu",
                        has_log=bool(log_path), has_hud=hud is not None,
                        hud_moving=(lambda: hud.is_moving()) if hud is not None else None,
                        log_warn=con.warn)
        if tray.start():
            tray.set_status("Starting...")
            con.info("Tray icon ready (right-click it to test the voice, open the voice picker, or quit).")
        else:
            con.warn("Tray icon could not start; continuing without it.")
            tray = None
    watcher = StatusWatcher(cfg.journal_dir)
    proc: ProcessMemory | None = None
    unsupported: ProcessMemory | None = None
    tracker: ShieldMemoryReader | None = None
    profile: BuildProfile | None = None
    last_entity = 0
    pending_baseline = True
    next_status_print = 0.0
    next_tray_refresh = 0.0
    next_watch = 0.0
    next_missing = 0.0
    poll_interval = 1.0 / cfg.poll_hz
    next_tick = time.perf_counter()
    freshness = TelemetryFreshness.for_poll_rate(cfg.poll_hz)
    picker = VoicePickerProcess(args)
    engine_load: SpeechEngineLoader | None = None
    retired_tts: list[threading.Thread] = []

    def _retire_tts(old: Any) -> None:
        """Close a replaced engine off the main loop so telemetry keeps polling.

        Only called once the old engine has finished its current line and its
        spoken queue is empty, so closing without draining cannot cut off a
        confirmed alert and two voices never play at once."""
        if old is None:
            return
        def _close() -> None:
            try:
                old.close(drain=False)
            except Exception:
                pass
        t = threading.Thread(target=_close, name="tts-retire", daemon=True)
        t.start()
        retired_tts.append(t)

    def _tts_draining(engine: Any) -> bool:
        """Non-blocking check: is this engine still playing or holding speech?"""
        if engine is None:
            return False
        probe = getattr(engine, "has_pending_speech", None)
        if probe is None:
            return False
        try:
            return bool(probe())
        except Exception:
            return False

    def _discard_combat_speech() -> None:
        """Drop old-ship combat callouts that haven't played; keep manual speech."""
        if tts is None:
            return
        purge = getattr(tts, "discard_pending_combat", None)
        if purge is None:
            return
        try:
            purge()
        except Exception:
            pass

    def _clear_hud_alerts() -> None:
        """Clear the HUD toast and threshold highlights on a ship/session change."""
        if hud is None:
            return
        clear = getattr(hud, "clear_combat_alerts", None)
        if clear is not None:
            clear()

    try:
        while True:
            now_wall = time.time()

            # -- deferred voice work (non-blocking): picker close + engine load
            picker_rc = picker.poll()
            if picker_rc is not None:
                if picker_rc == 0:
                    changed = _read_tts_settings(config_path_for_args(args))
                    if changed is None:
                        con.warn("The voice picker closed, but the saved voice settings could not be read.")
                    elif changed[0] != cfg.tts_voice or changed[1] != cfg.tts_engine:
                        if not cfg.tts_enabled:
                            cfg = replace(cfg, tts_voice=changed[0], tts_engine=changed[1])
                            con.info(f"Voice updated: engine={cfg.tts_engine}, voice={cfg.tts_voice}.")
                        elif engine_load is not None:
                            con.warn("A voice switch is already being prepared; "
                                     "the newest change will apply next time.")
                        else:
                            new_cfg = replace(cfg, tts_voice=changed[0], tts_engine=changed[1])
                            engine_load = SpeechEngineLoader(new_cfg, log=con.warn,
                                                             phrases=state.all_phrases())
                            engine_load.start()
                            con.info(f"Preparing voice: engine={new_cfg.tts_engine}, "
                                     f"voice={new_cfg.tts_voice}...")
                else:
                    con.warn(f"Voice picker exited with code {picker_rc}.")
            if engine_load is not None and engine_load.poll():
                if engine_load.peek_engine() is None or not _tts_draining(tts):
                    job = engine_load
                    engine_load = None
                    engine = job.take_engine()
                    if engine is not None:
                        old_tts = tts
                        tts = engine
                        cfg = job.cfg
                        con.info(f"Speech switched: {tts_engine_label(cfg)}.")
                        con.info(f"Voice updated: engine={cfg.tts_engine}, voice={cfg.tts_voice}.")
                        if old_tts is not None:
                            _retire_tts(old_tts)
                    else:
                        con.warn(f"The new voice could not start ({job.error or 'speech engine failed'}); "
                                 "keeping the previous speech engine.")
                # else: the replacement engine is ready, but the current voice is
                # still playing or has queued announcements. Keep it active and
                # retry on the next loop tick (non-blocking) so nothing confirmed
                # is cut off by close(drain=False) and voices never overlap.

            if tray is not None:
                action = tray.get_action()
                if action == "quit":
                    con.info("Quit requested from the tray icon.")
                    break
                if action == "test":
                    if tts is None:
                        con.warn("Speech is disabled, so there is nothing to test.")
                    else:
                        phrases = state.all_phrases()[:3] or [cfg.phrase.format(pct="75")]
                        text = " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in phrases)
                        con.info(f'Testing speech ({tts_engine_label(cfg)}): "{text}"')
                        tts.speak(text)
                elif action == "voice":
                    if picker.active:
                        con.info("The voice picker is already open.")
                    elif engine_load is not None:
                        con.info("A voice switch is still being prepared; please wait a moment.")
                    else:
                        try:
                            picker.start()
                        except OSError as exc:
                            con.warn(f"Could not open the voice picker: {exc}")
                        else:
                            con.info("Opening the voice picker... "
                                     "(live monitoring continues while it is open)")
                elif action == "move":
                    if hud is not None:
                        was_moving = hud.is_moving()
                        hud.toggle_move()
                        if was_moving:
                            con.info("HUD move mode off - the panel is click-through again.")
                        else:
                            con.info("HUD move mode on - drag the panel with the left mouse button, "
                                     "right-click the panel to lock it.")
                    else:
                        con.warn("The HUD is disabled, so there is nothing to move.")
                elif action == "reset_hud":
                    if hud is not None:
                        hud.reset_position()
                        try:
                            save_hud_position_to_config(config_path, position="anchor")
                        except ConfigError as exc:
                            con.warn(f"Could not save HUD position: {exc}")
                        else:
                            con.info("HUD position reset to the configured corner (hud.anchor).")
                    else:
                        con.warn("The HUD is disabled, so there is nothing to reset.")
                elif action == "log" and log_path:
                    try:
                        os.startfile(log_path)  # type: ignore[attr-defined]
                    except OSError as exc:
                        con.warn(f"Could not open the log file: {exc}")

            if unsupported is not None:
                if not unsupported.alive():
                    unsupported.close()
                    unsupported = None
                else:
                    if hud is not None:
                        hud.set_searching()
                    if tray is not None:
                        tray.set_status("Unsupported game build - waiting for game exit")
                    time.sleep(0.25)
                    continue

            if proc is None:
                pids = find_game_pids()
                if not pids:
                    if hud is not None:
                        hud.set_searching()
                    if tray is not None:
                        tray.set_status("Waiting for Elite Dangerous")
                    if now_wall >= next_missing:
                        con.info(f"Waiting for {GAME_EXE} to start...")
                        next_missing = now_wall + 15.0
                    time.sleep(0.4)
                    next_tick = time.perf_counter()
                    continue
                pid = pids[0]
                try:
                    proc = ProcessMemory.open(pid)
                except OSError as exc:
                    if now_wall >= next_missing:
                        con.warn(f"Could not open {GAME_EXE} (pid {pid}): {exc}")
                        next_missing = now_wall + 5.0
                    time.sleep(0.5)
                    next_tick = time.perf_counter()
                    continue
                try:
                    sha = sha256_file(proc.exe_path)
                except OSError as exc:
                    con.error(f"Could not read game exe for build identification: {exc}")
                    proc.close()
                    proc = None
                    time.sleep(2.0)
                    next_tick = time.perf_counter()
                    continue
                profile = BUILD_PROFILES.get(sha)
                if profile is None:
                    con.error(
                        "Unsupported EliteDangerous64.exe build - refusing to guess offsets. "
                        f"SHA-256: {sha}. See README 'Game updates' to add a new profile."
                    )
                    unsupported = proc
                    proc = None
                    profile = None
                    continue
                tracker = ShieldMemoryReader(proc, profile, log_info=con.info, log_debug=con.debug)
                tracker.fuel_check_interval_s = cfg.fuel_check_interval_s
                state.reset()
                last_entity = 0
                pending_baseline = True
                next_status_print = 0.0
                next_tray_refresh = 0.0
                freshness.reset()
                _discard_combat_speech()
                _clear_hud_alerts()
                con.info(f"Attached: pid={pid}, module base=0x{proc.module_base:X}, "
                         f"size={proc.module_size / (1024 * 1024):.1f} MB")
                con.info(f"Build: {profile.game_version} ({profile.build_id[:12]}...) | {proc.exe_path}")
                if hud is not None:
                    hud.set_game_pid(pid)
                if tray is not None:
                    tray.set_status("Attached - waiting to lock onto your ship")

            # -- housekeeping: Status.json + journal tail (4 Hz)
            if now_wall >= next_watch:
                next_watch = now_wall + 0.25
                if retired_tts:
                    retired_tts[:] = [t for t in retired_tts if t.is_alive()]
                watcher.read_status()
                for ev in watcher.poll_journal():
                    etype = ev.get("event")
                    if etype in ("Loadout", "ShipyardSwap", "Resurrect", "Died"):
                        ship = ev.get("Ship") or ev.get("ShipType") or ""
                        name = ev.get("ShipName") or ""
                        detail = " ".join(x for x in (str(ship), f'"{name}"' if name else "") if x)
                        con.info(f"Journal: {etype}" + (f" ({detail})" if detail else "")
                                 + " -> relocking, re-baselining")
                        tracker.request_relock(f"journal {etype}")
                        _discard_combat_speech()
                        _clear_hud_alerts()
                        pending_baseline = True
                    elif etype == "ShieldState":
                        con.debug(f"Journal: ShieldState ShieldsUp={ev.get('ShieldsUp')}")
                    elif etype == "HullDamage":
                        con.debug(f"Journal: HullDamage Health={ev.get('Health')} Fighter={ev.get('Fighter')}")

            # -- memory poll
            try:
                fallback_hint = watcher.status_fuel_hint()
                sample = tracker.poll(fallback_hint) if tracker is not None else None
            except ProcessExited:
                con.info(f"{GAME_EXE} exited (pid {proc.pid if proc else 0}).")
                if proc is not None:
                    proc.close()
                tracker = None
                proc = None
                profile = None
                state.reset()
                last_entity = 0
                pending_baseline = True
                next_missing = 0.0
                next_tray_refresh = 0.0
                freshness.reset()
                _discard_combat_speech()
                _clear_hud_alerts()
                if hud is not None:
                    hud.set_searching()
                    hud.set_game_pid(None)
                if tray is not None:
                    tray.set_status("Waiting for Elite Dangerous")
                time.sleep(0.2)
                next_tick = time.perf_counter()
                continue

            if sample is not None:
                recovered, gap = freshness.mark_valid(time.monotonic())
                long_gap = freshness.last_gap_long
                did_baseline = False
                if recovered:
                    gap_txt = f" after {gap:.1f}s" if gap is not None else ""
                    con.info(f"Telemetry recovered{gap_txt}; live updates resumed.")
                    next_status_print = 0.0
                    next_tray_refresh = now_wall + cfg.status_interval_s
                    if tray is not None:
                        tray.set_status(f"Shields {sample.ratio * 100:.1f}% - live")
                    state.clear_pending()
                elif long_gap:
                    # The loop itself stalled between two valid readings (no poll
                    # returned None). Treat it like a stale gap so pre-gap partial
                    # confirmations and re-arm counts cannot combine with this
                    # sample, while confirmed armed state for the same ship stays.
                    state.clear_pending()
                    gap_txt = f" of {gap:.1f}s" if gap is not None else ""
                    con.info(f"Telemetry gap{gap_txt} between readings; "
                             "pending confirmations cleared.")
                    next_tray_refresh = now_wall + cfg.status_interval_s
                    if tray is not None:
                        tray.set_status(f"Shields {sample.ratio * 100:.1f}% - live")
                if pending_baseline or last_entity != sample.entity:
                    if last_entity and last_entity != sample.entity:
                        con.info(f"Player ship entity changed: 0x{last_entity:X} -> 0x{sample.entity:X}; "
                                 "thresholds re-baselined silently")
                        # Confirmed ship change: old-ship speech that has not
                        # started, its toast and threshold highlights must not
                        # leak onto the new ship.
                        _discard_combat_speech()
                        _clear_hud_alerts()
                    state.baseline(sample.ratio, hull_ratio=sample.hull_ratio)
                    last_entity = sample.entity
                    pending_baseline = False
                    did_baseline = True
                    con.debug(f"Baseline at {sample.ratio * 100:.1f}%; armed: {state.armed_text()}; "
                              f"hull armed: {state.hull_armed_text()}")
                for ann in state.update_announcements(sample.ratio):
                    con.announce(ann.text, sample.ratio)
                    if tts is not None:
                        tts.speak(ann.text, category=ann.category)
                    if hud is not None:
                        is_recovery = ann.category == ANNOUNCE_SHIELD_RECOVERY
                        hud.toast(ann.text, "recovery" if is_recovery else "warning",
                                  threshold=_phrase_threshold(state, ann.text, is_recovery),
                                  category=ann.category)
                for ann in state.update_hull_announcements(sample.hull_ratio):
                    con.announce(ann.text, sample.hull_ratio if sample.hull_ratio is not None else 0.0,
                                 label="hull")
                    if tts is not None:
                        tts.speak(ann.text, category=ann.category)
                    if hud is not None:
                        hud.toast(ann.text, "hull",
                                  hull_threshold=_hull_phrase_threshold(state, ann.text),
                                  category=ann.category)
                if hud is not None:
                    hud.update(sample, state, tracker.live_status if tracker is not None else None)
                if did_baseline:
                    next_tray_refresh = now_wall + cfg.status_interval_s
                    if tray is not None:
                        tray.set_status(f"Shields {sample.ratio * 100:.1f}% - live")
                # Tray refresh is independent of the console status line so the
                # tray keeps tracking valid readings even with status_line false.
                if now_wall >= next_tray_refresh:
                    next_tray_refresh = now_wall + cfg.status_interval_s
                    if tray is not None:
                        tray.set_status(f"Shields {sample.ratio * 100:.1f}% - live")
                if cfg.status_line and now_wall >= next_status_print:
                    next_status_print = now_wall + cfg.status_interval_s
                    con.info(format_status_line(sample, tracker, state))
                if con.verbose:
                    con.debug(f"poll: shield={sample.ratio * 100:.2f}% hull="
                              f"{'n/a' if sample.hull_ratio is None else f'{sample.hull_ratio * 100:.2f}%'} "
                              f"entity=0x{sample.entity:X} slot=0x{sample.slot_addr:X}")
            elif tracker is not None:
                # Readings are missing: allow a brief transient failure without
                # flicker, but don't count samples across it as consecutive.
                state.clear_pending()
                just_stale, gap = freshness.check_missing(time.monotonic())
                if just_stale:
                    if hud is not None:
                        hud.set_searching()
                    if tray is not None:
                        tray.set_status("Waiting for fresh ship telemetry")
                    gap_txt = f" for {gap:.1f}s" if gap is not None else ""
                    con.info(f"Telemetry stale{gap_txt} (no valid readings); "
                             "HUD and tray switched to searching until data returns.")

            next_tick += poll_interval
            delay = next_tick - time.perf_counter()
            if delay < -0.2:
                next_tick = time.perf_counter()
                delay = 0.0
            if delay > 0:
                time.sleep(delay)
    except KeyboardInterrupt:
        con.info("Stopping.")
        return 0
    finally:
        picker.terminate()
        if engine_load is not None:
            engine_load.cancel()
            engine_load = None
        if tray is not None:
            tray.stop()
        if hud is not None:
            hud.close()
        if tts is not None:
            tts.close(drain=True, timeout=8.0)
        deadline = time.monotonic() + 1.5
        for worker in retired_tts:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if worker.is_alive():
                worker.join(timeout=remaining)
        if proc is not None:
            proc.close()
        if unsupported is not None:
            unsupported.close()
        con.close()
    return 0


# ---------------------------------------------------------------------------
# Offline simulation / TTS self-test
# ---------------------------------------------------------------------------


def parse_simulate_spec(spec: str) -> list[float]:
    ratios: list[float] = []
    for token in spec.replace(";", ",").split(","):
        token = token.strip()
        if not token:
            continue
        count = 1
        if "*" in token:
            val_part, cnt_part = token.split("*", 1)
            try:
                count = int(cnt_part.strip())
            except ValueError as exc:
                raise ValueError(f"bad repeat count in '{token}'") from exc
            if not (1 <= count <= 100000):
                raise ValueError(f"repeat count out of range in '{token}'")
            token = val_part.strip()
        try:
            pct = float(token)
        except ValueError as exc:
            raise ValueError(f"bad percentage '{token}'") from exc
        if not (0.0 <= pct <= 100.0):
            raise ValueError(f"value {pct} is outside 0..100 (simulate values are percentages)")
        ratios.extend([pct / 100.0] * count)
    if not ratios:
        raise ValueError("simulation sequence is empty")
    return ratios


def run_simulate(cfg: AppConfig, args: argparse.Namespace) -> int:
    hull_mode = args.simulate is None
    spec = getattr(args, "simulate_hull", None) if hull_mode else args.simulate
    if spec is None:
        return 2
    try:
        ratios = parse_simulate_spec(spec)
    except ValueError as exc:
        print(f"Simulation error: {exc}", file=sys.stderr)
        return 2
    state = make_state(cfg)
    if hull_mode:
        if state.hull_thresholds:
            desc = f"hull thresholds: {_compact_thresholds(list(state.hull_thresholds))}%"
        else:
            desc = "hull thresholds: (none) - hull callouts are disabled"
        print(f"{APP_NAME} hull simulation - {desc} | confirm: {cfg.confirm_samples} sample(s)")
    else:
        print(f"{APP_NAME} simulation - {describe_cfg(cfg)} | "
              f"down: {'on' if cfg.announce_down else 'off'}")
    tts: SapiTts | PiperTts | KokoroTts | None = None
    if args.speak:
        tts = make_tts(cfg, log=lambda m: print(f"[tts] {m}", file=sys.stderr))
        if hasattr(tts, "drop_stale"):
            tts.drop_stale = False  # simulation speaks every line in order
        print(f"[tts] engine: {tts_engine_label(cfg)}", file=sys.stderr)
        if not tts.prewarm():
            print("[tts] warning: speech worker failed to start; announcements will be printed only",
                  file=sys.stderr)
            tts.close(drain=False)
            tts = None
    hull_ready = False
    for index, ratio in enumerate(ratios, 1):
        pct = ratio * 100.0
        if hull_mode:
            if not hull_ready:
                state.baseline(1.0, hull_ratio=ratio)
                hull_ready = True
                print(f"  step {index:>3}  {pct:6.1f}%   baseline (armed: {state.hull_armed_text()})")
                continue
            phrases = state.update_hull(ratio)
            armed_txt = state.hull_armed_text()
        else:
            if not state.baselined:
                state.baseline(ratio)
                print(f"  step {index:>3}  {pct:6.1f}%   baseline (armed: {state.armed_text()})")
                continue
            phrases = state.update(ratio)
            armed_txt = state.armed_text()
        line = f"  step {index:>3}  {pct:6.1f}%"
        if phrases:
            for phrase in phrases:
                line += f'   >>> SPEAK: "{phrase}"'
                if tts is not None:
                    tts.speak(phrase)
        if args.verbose:
            line += f"   [armed: {armed_txt}]"
        print(line)
    if tts is not None:
        tts.close(drain=True, timeout=30.0)
    return 0


def run_hud_preview(cfg: AppConfig, args: argparse.Namespace) -> int:
    """Show the HUD overlay with a demo sequence (no game or speech needed)."""
    _require_windows()
    if not cfg.hud_enabled:
        print("HUD is disabled in config; enable it or pass --hud.", file=sys.stderr)
        return 2
    state = make_state(cfg)
    # The preview has no game window to focus, so never hide it for focus loss.
    preview_cfg = replace(cfg, hud_hide_when_unfocused=False)
    hud = HudOverlay(preview_cfg, log_info=print, log_warn=lambda m: print(m, file=sys.stderr))
    if not hud.start():
        print("HUD overlay could not start.", file=sys.stderr)
        return 2
    print(f"{APP_NAME} HUD preview - {describe_cfg(cfg)} (Ctrl+C to stop)")
    sequence = [100, 88, 74, 74, 62, 49, 49, 38, 24, 24, 18, 9, 4, 0, 0, 12, 25, 25, 50, 50, 75, 100, 100]
    hull_sequence = [100, 100, 100, 100, 100, 90, 90, 74, 74, 70, 50, 50, 48, 24, 24, 22, 10, 9, 5, 4, 40, 80, 100]
    recovery_phrases = {state.recovery_phrase_for(r) for r in state.recovery_thresholds}
    try:
        for index, (pct, hull_pct) in enumerate(zip(sequence, hull_sequence), 1):
            ratio = pct / 100.0
            hull_ratio = hull_pct / 100.0
            sample = ShieldSample(ratio=ratio, hull_ratio=hull_ratio, shield_max_mj=7195.0,
                                  hull_max=1000.0, entity=0x1234, slot_addr=0x5678,
                                  timestamp=time.time())
            if not state.baselined:
                state.baseline(ratio, hull_ratio=hull_ratio)
                print(f"  step {index:>2}  {pct:5.1f}%   baseline")
            else:
                line = f"  step {index:>2}  {pct:5.1f}%"
                for phrase in state.update(ratio):
                    line += f'   >>> "{phrase}"'
                    is_recovery = phrase in recovery_phrases
                    hud.toast(phrase, "recovery" if is_recovery else "warning",
                              threshold=_phrase_threshold(state, phrase, is_recovery))
                for phrase in state.update_hull(hull_ratio):
                    line += f'   >>> "{phrase}"'
                    hud.toast(phrase, "hull",
                              hull_threshold=_hull_phrase_threshold(state, phrase))
                print(line)
            hud.update(sample, state, None)
            time.sleep(0.55)
        time.sleep(1.5)
    except KeyboardInterrupt:
        pass
    finally:
        hud.close()
    return 0


def run_move_hud(cfg: AppConfig, args: argparse.Namespace) -> int:
    """Show the HUD panel in drag mode, save its position to config.json, then exit."""
    _require_windows()
    if not cfg.hud_enabled:
        print("HUD is disabled in config; enable it or pass --hud.", file=sys.stderr)
        return 2
    if not _acquire_single_instance():
        print("ED Shield Callout is already running. Right-click the tray shield icon and "
              "choose 'Move HUD...' to move the live overlay (or quit it first).", file=sys.stderr)
        return 2
    config_path = config_path_for_args(args)
    state = make_state(cfg)
    move_cfg = replace(cfg, hud_hide_when_unfocused=False)

    def on_moved(x: int, y: int) -> None:
        try:
            save_hud_position_to_config(config_path, position="free", x=x, y=y)
        except ConfigError as exc:
            print(f"Could not save HUD position: {exc}", file=sys.stderr)
            return
        print(f"HUD position saved: x={x}, y={y} -> {config_path}", flush=True)

    hud = HudOverlay(move_cfg, log_info=print,
                     log_warn=lambda m: print(m, file=sys.stderr), on_moved=on_moved)
    try:
        if not hud.start():
            print("HUD overlay could not start.", file=sys.stderr)
            return 2
        state.baseline(1.0)
        sample = ShieldSample(ratio=1.0, hull_ratio=0.86, shield_max_mj=7195.0,
                              hull_max=1000.0, entity=1, slot_addr=2, timestamp=time.time())
        hud.update(sample, state, None)
        hud.begin_move()
        print(f"{APP_NAME} HUD move - drag the panel with the left mouse button, right-click "
              "the panel to lock it and exit (Ctrl+C also stops).", flush=True)
        try:
            while not hud.move_finished.wait(0.1):
                if hud.error:
                    print(f"HUD overlay stopped: {hud.error}", file=sys.stderr)
                    break
        except KeyboardInterrupt:
            pass
    finally:
        hud.close()
        _release_single_instance()
    return 0


def run_test_tts(cfg: AppConfig, args: argparse.Namespace) -> int:
    if not cfg.tts_enabled:
        print("Speech is disabled (tts.enabled=false or --no-tts); nothing to test.", file=sys.stderr)
        return 2
    tts = make_tts(cfg, log=lambda m: print(f"[tts] {m}", file=sys.stderr))
    state = make_state(cfg)
    phrases = state.all_phrases()[:3] or [cfg.phrase.format(pct="75")]
    text = " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in phrases)
    print(f"Testing speech ({tts_engine_label(cfg)}): \"{text}\"", flush=True)
    ok = tts.prewarm()
    if ok:
        ok = tts.speak_sync(text)
    if ok:
        print("Speech OK.")
    else:
        print("Speech FAILED. Run --list-voices, check the tts.* settings in config.json, "
              "and make sure an audio output device is available.", file=sys.stderr)
    tts.close(drain=False)
    return 0 if ok else 1


VOICE_PICKER_SAMPLE = ("Shields are at 90 percent. Shields are at 80 percent. "
                       "Shields are at 70 percent.")

# One audition line per supported G2P language so each voice is heard with
# text it is actually trained to speak (English for the af/am/bf/bm voices).
VOICE_PICKER_SAMPLES: dict[str, str] = {
    "en-us": VOICE_PICKER_SAMPLE,
    "en-gb": VOICE_PICKER_SAMPLE,
    "es": "Escudos al 90 por ciento. Escudos al 80 por ciento. Escudos al 70 por ciento.",
    "fr-fr": "Boucliers à 90 pour cent. Boucliers à 80 pour cent. Boucliers à 70 pour cent.",
    "hi": "ढाल 90 प्रतिशत पर है। ढाल 80 प्रतिशत पर है। ढाल 70 प्रतिशत पर है।",
    "it": "Scudi al 90 per cento. Scudi al 80 per cento. Scudi al 70 per cento.",
    "ja": "シールドは90パーセントです。シールドは80パーセントです。"
          "シールドは70パーセントです。",
    "pt-br": "Escudos a 90 por cento. Escudos a 80 por cento. Escudos a 70 por cento.",
    "cmn": "护盾为百分之九十。护盾为百分之八十。护盾为百分之七十。",
}


def voice_picker_sample(voice: str) -> str:
    """Audition line for a voice, in that voice's language."""
    return VOICE_PICKER_SAMPLES.get(kokoro_lang_for_voice(voice), VOICE_PICKER_SAMPLE)


def _voice_picker_groups(cfg: "AppConfig") -> list[dict[str, Any]]:
    """Voice groups for the picker: Kokoro language/gender groups first, Piper last."""
    tts_dir = tts_dir_for_config(cfg)
    kokoro = list_kokoro_voices(tts_dir)
    by_prefix: dict[str, list[str]] = {}
    for name in kokoro:
        by_prefix.setdefault(kokoro_voice_group(name), []).append(name)
    groups: list[dict[str, Any]] = []
    order = list(KOKORO_VOICE_GROUPS) + sorted(p for p in by_prefix if p not in KOKORO_VOICE_GROUPS)
    for prefix in order:
        names = by_prefix.get(prefix)
        if not names:
            continue
        info = KOKORO_VOICE_GROUPS.get(prefix)
        label = f"{info[0]} {info[1]}" if info else prefix
        groups.append({"engine": "kokoro", "label": label, "voices": sorted(names)})
    piper = list_piper_voices(tts_dir)
    if piper:
        groups.append({"engine": "piper", "label": "Piper (installed voices)", "voices": piper})
    return groups


def run_pick_voice(cfg: AppConfig, args: argparse.Namespace, *,
                   input_fn: Any = None, out_fn: Any = None,
                   tts_factory: Any = None) -> int:
    """Interactive voice picker: browse voices, audition them, save the chosen one."""
    if input_fn is None:
        if sys.stdin is None:
            _message_box("The voice picker needs a console window.\n\n"
                         "Run choose_voice.bat, or from a terminal:\n"
                         "  python ed_shield_callout.py --pick-voice", f"{APP_NAME} {APP_VERSION}")
            return 2
        input_fn = input
    out = out_fn or print
    config_path = config_path_for_args(args)
    groups = _voice_picker_groups(cfg)
    if not groups:
        out("No voices found in the tts folder (expected tts/kokoro/voices-v1.0.bin).")
        return 1
    by_voice: dict[str, tuple[str, str, list[str]]] = {}
    for g in groups:
        for name in g["voices"]:
            by_voice.setdefault(name, (g["engine"], g["label"], g["voices"]))

    engines: dict[str, Any] = {}
    picker_cache: dict[str, Any] = {"dir": None}

    def _close_engines() -> None:
        for engine_name in list(engines):
            try:
                engines[engine_name].close(drain=False)
            except Exception:
                pass
        engines.clear()
        tmp = picker_cache.get("dir")
        picker_cache["dir"] = None
        if tmp is not None and tts_factory is None:
            shutil.rmtree(str(tmp), ignore_errors=True)

    def _make_tts(engine_name: str, voice_name: str):
        if tts_factory is not None:
            return tts_factory(engine_name, voice_name)
        if picker_cache["dir"] is None:
            base = tts_dir_for_config(cfg)
            try:
                (base / "cache").mkdir(parents=True, exist_ok=True)
                picker_cache["dir"] = tempfile.mkdtemp(prefix="picker_", dir=str(base / "cache"))
            except OSError:
                picker_cache["dir"] = tempfile.mkdtemp(prefix="esc_voice_picker_")
        return make_tts(replace(cfg, tts_engine=engine_name, tts_voice=voice_name),
                        log=lambda m: out(f"[tts] {m}"),
                        voice=voice_name, cache_dir=picker_cache["dir"], drop_stale=False)

    def _speak(engine_name: str, voice_name: str) -> bool:
        try:
            if engine_name == "kokoro":
                tts_obj = engines.get("kokoro")
                if tts_obj is None:
                    tts_obj = _make_tts("kokoro", voice_name)
                    engines["kokoro"] = tts_obj
                if hasattr(tts_obj, "set_voice"):
                    tts_obj.set_voice(voice_name)
            else:
                tts_obj = _make_tts(engine_name, voice_name)  # each Piper voice is its own model
            ok = bool(tts_obj.prewarm())
            if ok:
                ok = bool(tts_obj.speak_sync(voice_picker_sample(voice_name)))
            if engine_name != "kokoro":
                try:
                    tts_obj.close(drain=False)
                except Exception:
                    pass
            return ok
        except Exception as exc:  # keep the picker alive even if playback fails
            out(f"  (could not play {voice_name}: {exc})")
            return False

    def _lookup(raw: str) -> tuple[str, str, str, list[str]] | None:
        q = raw.strip().lower()
        if not q:
            return None
        hits = [v for v in by_voice
                if v.lower() == q or ("_" in v and v.lower().split("_", 1)[1] == q)]
        if len(hits) != 1:
            return None
        v = hits[0]
        eng, label, group_list = by_voice[v]
        return v, eng, label, group_list

    def _audition(voice_name: str, engine_name: str,
                  group_voices: list[str]) -> tuple[str, str, str, list[str]]:
        """Play voices and read the follow-up key.

        Returns ``(verdict, voice_name, engine_name, group_voices)`` where verdict
        is ``save`` / ``quit`` / ``back`` and the voice is the last one auditioned
        (so [n] / a typed name changes what gets saved)."""
        index = group_voices.index(voice_name) if voice_name in group_voices else -1
        while True:
            shown = kokoro_voice_label(voice_name) if engine_name == "kokoro" else voice_name
            extra = f" [{engine_name}]" if engine_name != "kokoro" else ""
            out("")
            out(f"Playing {voice_name} - {shown}{extra}")
            out(f'  "{voice_picker_sample(voice_name)}"')
            if not _speak(engine_name, voice_name):
                out("  (audio could not be played here - you can still save this voice)")
            out("  [Enter] save as my voice   [r] replay   [n] next voice   [b] back   [q] cancel")
            try:
                ans = str(input_fn("> ")).strip().lower()
            except EOFError:
                return "quit", voice_name, engine_name, group_voices
            if ans == "":
                return "save", voice_name, engine_name, group_voices
            if ans == "r":
                continue
            if ans == "q":
                return "quit", voice_name, engine_name, group_voices
            if ans == "b":
                return "back", voice_name, engine_name, group_voices
            if ans == "n":
                if group_voices:
                    index = (index + 1) % len(group_voices)
                    voice_name = group_voices[index]
                continue
            if ans.isdigit() and group_voices and 1 <= int(ans) <= len(group_voices):
                index = int(ans) - 1
                voice_name = group_voices[index]
                continue
            found = _lookup(ans)
            if found is not None:
                voice_name, engine_name, _label, group_voices = found
                index = group_voices.index(voice_name) if voice_name in group_voices else -1
            else:
                out(f"  unknown voice '{ans}'")

    class _Done(Exception):
        def __init__(self, code: int):
            self.code = code

    def _finish_save(voice_name: str, engine_name: str) -> None:
        try:
            save_voice_to_config(config_path, voice_name, engine_name)
        except ConfigError as exc:
            out(f"\nCould not save the voice: {exc}")
            raise _Done(1)
        out("")
        out(f"Saved: engine={engine_name}, voice={voice_name} -> {config_path}")
        out("The new voice is used the next time ED Shield Callout starts "
            "(or right away when changed from the tray menu).")
        raise _Done(0)

    def _pick_group(group: dict[str, Any]) -> None:
        voices = group["voices"]
        while True:
            out("")
            title = group["label"] + ("" if group["engine"] == "kokoro" else f" [{group['engine']}]")
            out(title)
            for i, name in enumerate(voices, 1):
                if group["engine"] == "kokoro":
                    line = f"  {i:>2}. {name:<14} {kokoro_voice_nick(name)}"
                else:
                    line = f"  {i:>2}. {name}"
                if name == cfg.tts_voice and group["engine"] == cfg.tts_engine:
                    line += "   <- current"
                out(line)
            out("  b: back to groups   q: quit without saving")
            ans = str(input_fn("Pick a voice (number, name): ")).strip().lower()
            if ans == "b":
                return
            if ans == "q":
                raise _Done(0)
            if ans.isdigit() and 1 <= int(ans) <= len(voices):
                selected, engine_name = voices[int(ans) - 1], group["engine"]
                verdict, selected, engine_name, _voices = _audition(selected, engine_name, voices)
            else:
                found = _lookup(ans)
                if found is None:
                    out(f"  unknown voice '{ans}'")
                    continue
                selected, engine_name, _label, group_list = found
                verdict, selected, engine_name, _voices = _audition(selected, engine_name, group_list)
            if verdict == "save":
                _finish_save(selected, engine_name)
            if verdict == "quit":
                raise _Done(0)
            # "back": loop to the group page

    start_query = (getattr(args, "voice", None) or "").strip()
    try:
        if start_query:
            found = _lookup(start_query)
            if found is None:
                out(f"voice '{start_query}' not found - pick one from the list.")
            else:
                selected, engine_name, _label, group_list = found
                verdict, selected, engine_name, _voices = _audition(selected, engine_name, group_list)
                if verdict == "save":
                    _finish_save(selected, engine_name)
                if verdict == "quit":
                    raise _Done(0)
        while True:
            out("")
            out(f"{APP_NAME} {APP_VERSION} - voice picker")
            current = f"{cfg.tts_voice} ({cfg.tts_engine})"
            if cfg.tts_engine == "kokoro":
                current += f" - {kokoro_voice_label(cfg.tts_voice)}"
            out(f"Current voice: {current}")
            out("")
            out("Kokoro voices (bundled, recommended)")
            piper_entries: list[tuple[int, dict[str, Any], str]] = []
            for i, group in enumerate(groups, 1):
                marker = ("  <- current" if (group["engine"] == cfg.tts_engine
                                             and cfg.tts_voice in group["voices"]) else "")
                if group["engine"] == "kokoro":
                    out(f"  {i:>2}. {group['label']} ({len(group['voices'])}){marker}")
                else:
                    piper_entries.append((i, group, marker))
            if piper_entries:
                out("Piper voices (installed locally)")
                for i, group, marker in piper_entries:
                    out(f"  {i:>2}. {group['label']} ({len(group['voices'])}){marker}")
            out(f"  p. preview the current voice ({cfg.tts_voice})")
            out("  q. quit without saving")
            try:
                ans = str(input_fn(
                    "Pick a group number, type a voice name (e.g. bella), p, or q: ")).strip().lower()
            except EOFError:
                raise _Done(0)
            if ans in ("q", "quit"):
                raise _Done(0)
            if ans == "":
                continue
            if ans == "p":
                host = next((g for g in groups if g["engine"] == cfg.tts_engine
                             and cfg.tts_voice in g["voices"]), None)
                group_voices = host["voices"] if host else [cfg.tts_voice]
                verdict, selected, engine_name, _voices = _audition(
                    cfg.tts_voice, cfg.tts_engine, group_voices)
                if verdict == "save":
                    _finish_save(selected, engine_name)
                if verdict == "quit":
                    raise _Done(0)
                continue
            if ans.isdigit() and 1 <= int(ans) <= len(groups):
                _pick_group(groups[int(ans) - 1])
                continue
            found = _lookup(ans)
            if found is None:
                out(f"  unknown voice '{ans}' (use a group number, a voice name like bella, p, or q)")
                continue
            selected, engine_name, _label, group_list = found
            verdict, selected, engine_name, _voices = _audition(selected, engine_name, group_list)
            if verdict == "save":
                _finish_save(selected, engine_name)
            if verdict == "quit":
                raise _Done(0)
    except _Done as done:
        return done.code
    finally:
        _close_engines()


def run_list_voices(cfg: AppConfig) -> int:
    tts_dir = tts_dir_for_config(cfg)
    kokoro = list_kokoro_voices(tts_dir)
    piper = list_piper_voices(tts_dir)
    print(f"Open-source Kokoro voices in {tts_dir / KOKORO_DIRNAME / KOKORO_VOICES_NAME} "
          f"(tts.engine = \"kokoro\", default; tts.voice = one of these):")
    if kokoro:
        groups: dict[str, list[str]] = {}
        for name in kokoro:
            groups.setdefault(kokoro_voice_group(name), []).append(name)
        order = list(KOKORO_VOICE_GROUPS) + sorted(p for p in groups if p not in KOKORO_VOICE_GROUPS)
        for prefix in order:
            names = groups.get(prefix)
            if not names:
                continue
            entries = [
                v + ("  <- current" if (v == cfg.tts_voice and cfg.tts_engine == "kokoro") else "")
                for v in names
            ]
            info = KOKORO_VOICE_GROUPS.get(prefix)
            title = f"{info[0]} {info[1]}" if info else prefix
            print(f"  {title}: " + ", ".join(entries))
    else:
        print("  (none found - download kokoro-v1.0.onnx + voices-v1.0.bin, see README.md)")

    print()
    print(f"Open-source Piper voices in {tts_dir / PIPER_VOICE_DIRNAME} "
          f"(tts.engine = \"piper\"; set tts.voice to one of these):")
    if piper:
        for name in piper:
            marker = "  <- current" if name == cfg.tts_voice and cfg.tts_engine == "piper" else ""
            print(f"  {name}{marker}")
    else:
        print("  (none found - download one with the pip command in README.md)")

    print()
    print("Optional legacy engine \"sapi\" uses Windows SAPI voices "
          "(tts.voice = substring of the name, empty = system default):")
    try:
        sapi = list_sapi_voices()
    except Exception as exc:  # noqa: BLE001 - optional engine; report and continue
        print(f"  (could not query SAPI voices: {exc})")
    else:
        for line in sapi or ["(none reported)"]:
            print("  " + line)
    return 0 if (kokoro or piper or cfg.tts_engine == "sapi") else 1


# ---------------------------------------------------------------------------
# Diagnostics (--diagnose) and one-shot reading (--once)
# ---------------------------------------------------------------------------


def _fmt_opt(value: float | None, spec: str = ".3f") -> str:
    return "n/a" if value is None else format(value, spec)


def _diagnose_fuel(tracker: ShieldMemoryReader, proc: ProcessMemory,
                   profile: BuildProfile, hint: tuple[float, float] | None) -> None:
    spec = profile.fuel
    anchor = proc.module_base + spec.pool_rva + spec.slab_offset
    print(f"--- FuelManager (pool RVA 0x{spec.pool_rva:X}, vtable RVA 0x{spec.vtable_rva:X}) ---")
    try:
        slab = _u64(proc.read(anchor, 8))
    except MemoryReadError as exc:
        print(f"  anchor VA 0x{anchor:X}: unreadable ({exc})")
        return
    ok_ptr = "plausible" if _is_plausible_ptr(slab) else "INVALID pointer"
    print(f"  anchor VA 0x{anchor:X} -> slab 0x{slab:X} ({ok_ptr})")
    if not _is_plausible_ptr(slab):
        return
    buf = tracker._read_slab(slab)
    if buf is None:
        print("  slab unreadable")
        return
    print(f"  slab read: {len(buf)} bytes (size header at +0x48)")
    print(f"  selection hint: {hint if hint is not None else 'none'}")
    expected_vt = proc.module_base + spec.vtable_rva
    limit = len(buf) - FUEL_SLOT_SIZE
    vt_hits = 0
    valid = 0
    for off in range(spec.instance_offset, max(spec.instance_offset, limit + 1), 8):
        if _u64(buf, off) != expected_vt:
            continue
        vt_hits += 1
        entity = _u64(buf, off + COMP_ENTITY_OFFSET)
        view = parse_fuel(buf[off:off + FUEL_SLOT_SIZE])
        if not _is_plausible_ptr(entity):
            print(f"  slot +0x{off:X}: vtable OK, entity 0x{entity:X} not plausible -> ignored")
            continue
        if view is None:
            raw = [decode_xor_float(buf, off + o) for o in
                   (FUEL_MAIN_CAP_OFF, FUEL_MAIN_CUR_OFF, FUEL_RES_CAP_OFF, FUEL_RES_CUR_OFF)]
            print(f"  slot +0x{off:X}: vtable OK, entity 0x{entity:X}, fuel fields invalid "
                  f"(main_cur={_fmt_opt(raw[1])}, main_cap={_fmt_opt(raw[0])}, "
                  f"res_cur={_fmt_opt(raw[3])}, res_cap={_fmt_opt(raw[2])}) -> ignored")
            continue
        valid += 1
        score = score_fuel_candidate(view, hint)
        print(f"  slot +0x{off:X}: entity=0x{entity:X} main={view.main_current:.3f}/{view.main_capacity:.2f} "
              f"res={view.reservoir_current:.3f}/{view.reservoir_capacity:.2f} "
              f"burn={_fmt_opt(view.burn_rate, '.4f')} score={score}")
    print(f"  vtable matches: {vt_hits}; valid candidates: {valid}")


def _diagnose_defence(tracker: ShieldMemoryReader, proc: ProcessMemory,
                      profile: BuildProfile) -> None:
    spec = profile.defence
    anchor = proc.module_base + spec.pool_rva + spec.slab_offset
    print(f"--- DefenceSystem (pool RVA 0x{spec.pool_rva:X}, vtable RVA 0x{spec.vtable_rva:X}) ---")
    try:
        slab = _u64(proc.read(anchor, 8))
    except MemoryReadError as exc:
        print(f"  anchor VA 0x{anchor:X}: unreadable ({exc})")
        return
    ok_ptr = "plausible" if _is_plausible_ptr(slab) else "INVALID pointer"
    print(f"  anchor VA 0x{anchor:X} -> slab 0x{slab:X} ({ok_ptr})")
    if not _is_plausible_ptr(slab):
        return
    buf = tracker._read_slab(slab)
    if buf is None:
        print("  slab unreadable")
        return
    print(f"  slab read: {len(buf)} bytes (size header at +0x48)")
    expected_vt = proc.module_base + spec.vtable_rva
    limit = len(buf) - DEF_SLOT_SIZE
    vt_hits = 0
    valid = 0
    for off in range(spec.instance_offset, max(spec.instance_offset, limit + 1), 8):
        if _u64(buf, off) != expected_vt:
            continue
        vt_hits += 1
        entity = _u64(buf, off + COMP_ENTITY_OFFSET)
        view = parse_defence(buf[off:off + DEF_SLOT_SIZE])
        if not _is_plausible_ptr(entity):
            print(f"  slot +0x{off:X}: vtable OK, entity 0x{entity:X} not plausible -> ignored")
            continue
        if view is None or view.shield_ratio is None:
            raw_sh = decode_xor_float(buf, off + DEF_SHIELD_RATIO_OFF)
            raw_hu = decode_xor_float(buf, off + DEF_HULL_RATIO_OFF)
            print(f"  slot +0x{off:X}: vtable OK, entity 0x{entity:X}, shield/hull out of range "
                  f"(shield={raw_sh}, hull={raw_hu}) -> ignored")
            continue
        valid += 1
        print(f"  slot +0x{off:X}: entity=0x{entity:X} shields={view.shield_ratio * 100:.1f}% "
              f"hull={_fmt_opt(None if view.hull_ratio is None else view.hull_ratio * 100, '.1f')}% "
              f"shield_charge={_fmt_opt(view.shield_max_mj, '.1f')} MJ hull_max={_fmt_opt(view.hull_max, '.0f')}")
    print(f"  vtable matches: {vt_hits}; valid candidates: {valid}")


def run_diagnose(cfg: AppConfig, args: argparse.Namespace) -> int:
    pids = find_game_pids()
    if not pids:
        print(f"[x] {GAME_EXE} is not running. Start Elite Dangerous, load into your ship, then retry.")
        return 2
    try:
        proc = ProcessMemory.open(pids[0])
    except OSError as exc:
        print(f"[x] Could not open the game process: {exc}")
        return 2
    try:
        print(f"{APP_NAME} {APP_VERSION} - diagnostic snapshot")
        print(f"Process: {GAME_EXE} pid={proc.pid}")
        print(f"Module:  base=0x{proc.module_base:X}  size={proc.module_size / (1024 * 1024):.1f} MB")
        print(f"Image:   {proc.exe_path}")
        try:
            sha = sha256_file(proc.exe_path)
        except OSError as exc:
            print(f"[x] Could not hash the game executable: {exc}")
            return 2
        print(f"SHA-256: {sha}")
        profile = BUILD_PROFILES.get(sha)
        if profile is None:
            print("[x] This build is NOT in the verified offset table - refusing to guess offsets.")
            print("    Known build IDs:")
            for bid, prof in BUILD_PROFILES.items():
                print(f"      {bid}  ({prof.game_version})")
            return 2
        print(f"Profile: Elite Dangerous {profile.game_version}")
        print()
        watcher = StatusWatcher(cfg.journal_dir)
        status_json = watcher.read_status()
        print(f"Status.json ({watcher._status_path}):")
        if status_json is None:
            print("  unavailable or not valid JSON")
        else:
            age = time.time() - watcher.status_mtime
            flags = watcher.status_flags()
            up = "?" if flags is None else ("yes" if flags & STATUS_FLAG_SHIELDS_UP else "no")
            print(f"  file age={age:.1f}s  Flags={flags}  ShieldsUp={up}  Fuel={status_json.get('Fuel')!r}")
        print()
        tracker = ShieldMemoryReader(proc, profile)
        print("--- Live StatusManager probe ---")
        live = tracker._refresh_live_status()
        anchor = proc.module_base + profile.status.pool_rva + profile.status.slab_offset
        status_slab = tracker._slab_base(profile.status)
        print(f"  anchor VA 0x{anchor:X} -> slab "
              f"{'0x%X' % status_slab if status_slab else 'INVALID'}")
        if tracker._status_slot is not None:
            print(f"  instance 0x{tracker._status_slot:X} (vtable OK)")
        if live is not None:
            print(f"  fuel_main={live.fuel_main:.3f}  fuel_reservoir={live.fuel_reservoir:.3f}  "
                  f"Flags=0x{live.flags:X}  ShieldsUp={live.shields_up}  fuel_hint={live.fuel_hint}")
        else:
            print("  probe failed (Status.json fuel hint is the fallback)")
        print()
        hint = tracker._current_hint(watcher.status_fuel_hint())
        _diagnose_fuel(tracker, proc, profile, hint)
        print()
        _diagnose_defence(tracker, proc, profile)
        print()
        print("--- Lock result ---")
        try:
            sample = tracker.poll(watcher.status_fuel_hint())
        except ProcessExited:
            print("  game exited during diagnosis")
            return 2
        if sample is not None:
            hull = "n/a" if sample.hull_ratio is None else f"{sample.hull_ratio * 100:.1f}%"
            mj = "n/a" if sample.shield_max_mj is None else f"{sample.shield_max_mj:.1f} MJ"
            print(f"  LOCKED: entity=0x{sample.entity:X} slot=0x{sample.slot_addr:X}")
            print(f"  Shields={sample.ratio * 100:.2f}%  Hull={hull}  Shield charge={mj}")
            live = tracker.live_status
            if live is not None:
                print(f"  Live Flags: ShieldsUp={live.shields_up} (Flags=0x{live.flags:X})")
            return 0
        print(f"  NOT LOCKED: {tracker._lock_problem or 'no valid sample (see sections above)'}")
        print("  Make sure you are loaded into the game inside your ship (not the main menu / on foot).")
        return 1
    finally:
        proc.close()


def run_once(cfg: AppConfig, args: argparse.Namespace) -> int:
    deadline = time.monotonic() + max(0.5, float(args.wait))
    watcher = StatusWatcher(cfg.journal_dir)
    proc: ProcessMemory | None = None
    tracker: ShieldMemoryReader | None = None
    last_problem = ""
    try:
        while time.monotonic() < deadline:
            if proc is None:
                pids = find_game_pids()
                if not pids:
                    time.sleep(0.25)
                    continue
                try:
                    proc = ProcessMemory.open(pids[0])
                    sha = sha256_file(proc.exe_path)
                except OSError as exc:
                    print(f"[x] {exc}", file=sys.stderr)
                    return 2
                profile = BUILD_PROFILES.get(sha)
                if profile is None:
                    print(f"[x] Unsupported game build SHA-256: {sha}", file=sys.stderr)
                    return 2
                tracker = ShieldMemoryReader(proc, profile)
                tracker.fuel_check_interval_s = cfg.fuel_check_interval_s
            watcher.read_status()
            try:
                sample = tracker.poll(watcher.status_fuel_hint())
            except ProcessExited:
                print("[x] Game exited while waiting for a reading.", file=sys.stderr)
                return 2
            if sample is not None:
                hull = "n/a" if sample.hull_ratio is None else f"{sample.hull_ratio * 100:.1f}%"
                print(f"Shields: {sample.ratio * 100:.1f}%  Hull: {hull}  "
                      f"Entity: 0x{sample.entity:X}  Slot: 0x{sample.slot_addr:X}")
                return 0
            last_problem = tracker._lock_problem
            time.sleep(0.05)
        print(f"[x] Timed out after {args.wait:.1f}s waiting for a locked shield reading.", file=sys.stderr)
        if last_problem:
            print(f"    Last status: {last_problem}", file=sys.stderr)
        return 1
    finally:
        if proc is not None:
            proc.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class _RawVersionAction(argparse.Action):
    """``--version``: print the copyright/license block without argparse re-wrapping it."""

    def __init__(self, option_strings: list[str], dest: str, **kwargs: Any):
        super().__init__(option_strings, dest, nargs=0, **kwargs)

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        print(f"{APP_NAME} {APP_VERSION}\n{APP_COPYRIGHT}\n"
              f"License: {APP_LICENSE} (see LICENSE and NOTICE)\n{APP_URL}")
        parser.exit()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ed_shield_callout.py",
        description="Speak Elite Dangerous shield percentages (90% / 80% / 70% ...) by reading "
                    "the live shield ratio from the game process (read-only).",
    )
    parser.add_argument("--version", action=_RawVersionAction,
                        help="print version, copyright and license information and exit")
    parser.add_argument("--config", metavar="PATH",
                        help="config JSON path (default: config.json next to this script if present)")
    parser.add_argument("--simulate", metavar="VALUES",
                        help="offline state-machine simulation: comma-separated shield percentages; "
                             "use value*N to repeat, e.g. \"100,89*2,79*2,69*2,59*2\"")
    parser.add_argument("--simulate-hull", metavar="VALUES",
                        help="offline hull-alert simulation: comma-separated hull percentages; "
                             "use value*N to repeat, e.g. \"100,89*2,79*2,69*2\"")
    parser.add_argument("--speak", action="store_true",
                        help="with --simulate / --simulate-hull: actually speak announcements through TTS")
    parser.add_argument("--test-tts", action="store_true",
                        help="speak a test phrase through the configured TTS engine (Kokoro by default) and exit")
    parser.add_argument("--list-voices", action="store_true",
                        help="list available Kokoro and Piper voices (and optional legacy SAPI voices) and exit")
    parser.add_argument("--pick-voice", action="store_true",
                        help="interactive voice picker: audition voices and save your favourite to config.json")
    parser.add_argument("--voice", metavar="NAME",
                        help="use this voice for this run without changing config.json "
                             "(name or unique suffix, e.g. af_heart or heart)")
    parser.add_argument("--diagnose", action="store_true",
                        help="print one diagnostic snapshot of game memory + Status.json and exit")
    parser.add_argument("--once", action="store_true",
                        help="wait for a locked reading, print shield/hull percentage once, and exit")
    parser.add_argument("--wait", type=float, default=10.0, metavar="SECONDS",
                        help="timeout for --once (default: 10)")
    parser.add_argument("--no-tts", action="store_true", help="disable speech (console output only)")
    parser.add_argument("--hud", action="store_true",
                        help="force the on-screen HUD overlay on (overrides config)")
    parser.add_argument("--no-hud", action="store_true", help="disable the on-screen HUD overlay")
    parser.add_argument("--hud-preview", action="store_true",
                        help="show the HUD overlay with a demo sequence and exit (no game needed)")
    parser.add_argument("--move-hud", action="store_true",
                        help="show the HUD panel so you can drag it anywhere on screen; "
                             "right-click the panel to save the position to config.json and exit")
    parser.add_argument("--tray", action="store_true",
                        help="show a system-tray icon with a menu while running live "
                             "(automatic when started without a console, e.g. pythonw.exe)")
    parser.add_argument("--no-tray", action="store_true",
                        help="do not show the system-tray icon")
    parser.add_argument("--quiet", action="store_true",
                        help="suppress info/status lines (announcements are still printed)")
    parser.add_argument("--verbose", action="store_true", help="extra diagnostic logging")
    parser.add_argument("--thresholds", metavar="LIST",
                        help="override thresholds in percent, e.g. \"90,80,70,60,50\"")
    parser.add_argument("--confirm-samples", type=int, metavar="N",
                        help="override how many consecutive polls below a threshold are required")
    parser.add_argument("--log-file", metavar="PATH", help="append console output to a log file")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    windowless = _is_windowless()

    def fail(msg: str, code: int) -> int:
        if windowless:
            _message_box(msg, f"{APP_NAME} {APP_VERSION}")
        else:
            print(msg, file=sys.stderr)
        return code

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.thresholds is not None:
        try:
            parse_thresholds_text(args.thresholds)
        except ConfigError as exc:
            return fail(f"Argument error: {exc}", 2)
    if args.confirm_samples is not None and args.confirm_samples < 1:
        return fail("Argument error: --confirm-samples must be >= 1", 2)
    if args.simulate is not None and args.simulate_hull is not None:
        return fail("Argument error: use --simulate or --simulate-hull, not both", 2)
    try:
        cfg = load_config(args)
    except ConfigError as exc:
        return fail(f"Configuration error: {exc}", 2)

    def hold() -> None:
        """Keep a console spawned by a launcher (exe / tray) open until Enter."""
        if os.environ.get("ED_SHIELD_CONSOLE_HOLD") and sys.stdin is not None:
            try:
                input("\nPress Enter to close this window...")
            except EOFError:
                pass

    try:
        if args.pick_voice:
            rc = run_pick_voice(cfg, args)
            hold()
            return rc
        if args.list_voices:
            rc = run_list_voices(cfg)
            hold()
            return rc
        if args.test_tts:
            rc = run_test_tts(cfg, args)
            hold()
            return rc
        if args.diagnose:
            return run_diagnose(cfg, args)
        if args.once:
            return run_once(cfg, args)
        if args.simulate is not None or args.simulate_hull is not None:
            return run_simulate(cfg, args)
        if args.hud_preview:
            return run_hud_preview(cfg, args)
        if args.move_hud:
            rc = run_move_hud(cfg, args)
            if rc != 0:
                hold()  # launcher console stays open so a refusal can be read
            return rc
        _require_windows()
        if not _acquire_single_instance():
            already = ("ED Shield Callout is already running.\n\n"
                       "Right-click the shield icon in the system tray to test the voice, "
                       "change it, or quit.")
            if windowless:
                _message_box(already, APP_NAME, error=False)
            else:
                print(already, file=sys.stderr)
            return 0
        try:
            return run_live(cfg, args)
        finally:
            _release_single_instance()
    except KeyboardInterrupt:
        return 130
    except RuntimeError as exc:
        return fail(f"Error: {exc}", 2)
    except Exception as exc:  # noqa: BLE001 - never die silently under pythonw
        if not windowless:
            raise
        import traceback
        log_target = Path(cfg.log_file) if cfg.log_file else SCRIPT_DIR / "ed_shield_callout.log"
        try:
            with open(log_target, "a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc() + "\n")
        except OSError:
            pass
        _message_box(f"ED Shield Callout hit an unexpected error:\n{exc}\n\n"
                     f"Details were written to:\n{log_target}", f"{APP_NAME} {APP_VERSION}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
