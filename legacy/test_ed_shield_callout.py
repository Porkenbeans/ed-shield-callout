# ED Shield Callout tests - Copyright (C) 2026 Porkenbeans
# SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
"""Offline tests for ed_shield_callout (no game required)."""
from __future__ import annotations

import json
import math
import struct
import tempfile
import time
import unittest
from pathlib import Path

import ed_shield_callout as esc

BUILD = esc.BUILD_PROFILES[
    "b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae"
]
MB = 0x7FF600000000
MODULE_SIZE = 0x6400000
ANCHOR_FUEL = MB + BUILD.fuel.pool_rva + BUILD.fuel.slab_offset
ANCHOR_DEF = MB + BUILD.defence.pool_rva + BUILD.defence.slab_offset
ANCHOR_STATUS = MB + BUILD.status.pool_rva + BUILD.status.slab_offset


class FakeMemory:
    """Sparse fake of ProcessMemory used as a read-only 'reader'."""

    def __init__(self) -> None:
        self.module_base = MB
        self.module_size = MODULE_SIZE
        self.regions: dict[int, bytearray] = {}

    def add_region(self, base: int, size: int) -> int:
        self.regions[base] = bytearray(size)
        return base

    def write(self, addr: int, data: bytes) -> None:
        for base, buf in self.regions.items():
            if base <= addr and addr + len(data) <= base + len(buf):
                start = addr - base
                buf[start:start + len(data)] = data
                return
        raise AssertionError(f"FakeMemory.write outside mapped regions: 0x{addr:X}+{len(data)}")

    def read(self, addr: int, size: int) -> bytes:
        for base, buf in self.regions.items():
            if base <= addr and addr + size <= base + len(buf):
                start = addr - base
                return bytes(buf[start:start + size])
        raise esc.MemoryReadError(f"unmapped read 0x{addr:X}+{size}")


class World:
    """Builds synthetic game memory matching the 4.5.0.2 verified layout."""

    def __init__(self) -> None:
        self.mem = FakeMemory()
        self._next_slab = 0x1F300000000
        self.player_entity = 0x1F200000000
        self.npc_entity = 0x1F200010000
        self.fuel_slab = 0
        self.def_slab = 0
        self.status_slab = 0

    def _new_slab(self) -> int:
        base = self._next_slab
        self._next_slab += 0x100000
        self.mem.add_region(base, 0x8000)
        self.mem.write(base + 0x48, struct.pack("<Q", 0x8000))
        return base

    def _attach_anchor(self, anchor: int, slab: int) -> None:
        if not any(b <= anchor and anchor + 8 <= b + len(buf) for b, buf in self.mem.regions.items()):
            self.mem.add_region(anchor - 0x30, 0x40)
        self.mem.write(anchor, struct.pack("<Q", slab))

    def fuel_slot(self, slab: int, off: int, entity: int, *, main_cur: float,
                  main_cap: float = 32.0, res_cur: float = 0.63, res_cap: float = 1.13,
                  burn: float = 0.0, vtable: int | None = None) -> None:
        slot = bytearray(esc.FUEL_SLOT_SIZE)
        struct.pack_into("<Q", slot, 0, MB + (BUILD.fuel.vtable_rva if vtable is None else vtable))
        struct.pack_into("<Q", slot, esc.COMP_ENTITY_OFFSET, entity)
        slot[esc.FUEL_MAIN_CAP_OFF:esc.FUEL_MAIN_CAP_OFF + 8] = esc.encode_xor_float(main_cap)
        slot[esc.FUEL_MAIN_CUR_OFF:esc.FUEL_MAIN_CUR_OFF + 8] = esc.encode_xor_float(main_cur)
        slot[esc.FUEL_RES_CAP_OFF:esc.FUEL_RES_CAP_OFF + 8] = esc.encode_xor_float(res_cap)
        slot[esc.FUEL_RES_CUR_OFF:esc.FUEL_RES_CUR_OFF + 8] = esc.encode_xor_float(res_cur)
        struct.pack_into("<d", slot, esc.FUEL_BURN_F64_OFF, burn)
        self.mem.write(slab + off, bytes(slot))

    def def_slot(self, slab: int, off: int, entity: int, *, shield: float,
                 hull: float = 0.97, max_mj: float = 412.5, hull_max: float = 1500.0,
                 vtable: int | None = None) -> None:
        slot = bytearray(esc.DEF_SLOT_SIZE)
        struct.pack_into("<Q", slot, 0, MB + (BUILD.defence.vtable_rva if vtable is None else vtable))
        struct.pack_into("<Q", slot, esc.COMP_ENTITY_OFFSET, entity)
        slot[esc.DEF_SHIELD_RATIO_OFF:esc.DEF_SHIELD_RATIO_OFF + 8] = esc.encode_xor_float(shield)
        slot[esc.DEF_SHIELD_MAX_MJ_OFF:esc.DEF_SHIELD_MAX_MJ_OFF + 8] = esc.encode_xor_float(max_mj)
        struct.pack_into("<f", slot, esc.DEF_HULL_MAX_F32_OFF, hull_max)
        slot[esc.DEF_HULL_RATIO_OFF:esc.DEF_HULL_RATIO_OFF + 8] = esc.encode_xor_float(hull)
        self.mem.write(slab + off, bytes(slot))

    def status_slot(self, slab: int, off: int, *, fuel_main: float, fuel_res: float,
                    flags: int = 0) -> None:
        slot = bytearray(esc.STATUS_READ_SIZE)
        struct.pack_into("<Q", slot, 0, MB + BUILD.status.vtable_rva)
        for i in range(32):
            slot[esc.STATUS_FLAGS_BASE + i] = 1 if (flags & (1 << i)) else 0
        struct.pack_into("<f", slot, esc.STATUS_FUEL_MAIN_OFF, fuel_main)
        struct.pack_into("<f", slot, esc.STATUS_FUEL_RES_OFF, fuel_res)
        self.mem.write(slab + off, bytes(slot))

    def build(self, *, with_fuel: bool = True, with_defence: bool = True,
              with_status: bool = True) -> "World":
        if with_status:
            self.status_slab = self._new_slab()
            self._attach_anchor(ANCHOR_STATUS, self.status_slab)
            self.status_slot(self.status_slab, 0x80, fuel_main=28.42, fuel_res=0.63,
                             flags=(1 << 0) | (1 << 3))
        if with_fuel:
            self.fuel_slab = self._new_slab()
            self._attach_anchor(ANCHOR_FUEL, self.fuel_slab)
            # NPC slot first, player slot later in the slab (multi-ship slab case).
            self.fuel_slot(self.fuel_slab, 0x80, self.npc_entity, main_cur=12.0,
                           main_cap=16.0, res_cur=0.2, burn=0.0)
            self.fuel_slot(self.fuel_slab, 0x500, self.player_entity, main_cur=28.42,
                           main_cap=32.0, res_cur=0.63, res_cap=1.13, burn=0.0004)
        if with_defence:
            self.def_slab = self._new_slab()
            self._attach_anchor(ANCHOR_DEF, self.def_slab)
            self.def_slot(self.def_slab, 0x80, self.npc_entity, shield=0.5,
                          hull=0.8, max_mj=100.0, hull_max=500.0)
            self.def_slot(self.def_slab, 0x700, self.player_entity, shield=0.823,
                          hull=0.97, max_mj=412.5, hull_max=1500.0)
            # Slot with the right vtable but an implausible entity must be skipped.
            self.def_slot(self.def_slab, 0x1A00, 0, shield=0.42)
            # Slot with the right vtable and plausible entity but garbage (all zero) fields must be skipped.
            garbage = bytearray(esc.DEF_SLOT_SIZE)
            struct.pack_into("<Q", garbage, 0, MB + BUILD.defence.vtable_rva)
            struct.pack_into("<Q", garbage, esc.COMP_ENTITY_OFFSET, 0x1F200020000)
            self.mem.write(self.def_slab + 0x2400, bytes(garbage))
            # Slot with an out-of-range shield ratio must also be skipped.
            self.def_slot(self.def_slab, 0x3000, 0x1F200020000, shield=3.5)
        return self


def make_tracker(world: World) -> esc.ShieldMemoryReader:
    tracker = esc.ShieldMemoryReader(world.mem, BUILD)
    tracker.RELOCK_INTERVAL_S = 0.0
    tracker.fuel_check_interval_s = 0.0
    return tracker


class DecoderTests(unittest.TestCase):
    def test_xor_float_roundtrip_with_masks(self) -> None:
        for value, mask in [(0.0, 0), (1.0, 0xA5A51234), (0.75, 0xDEADBEEF),
                            (24.7, 0x12345678), (1.13, 0xFFFFFFFF), (0.0001, 5)]:
            buf = esc.encode_xor_float(value, mask)
            got = esc.decode_xor_float(buf, 0)
            expected = struct.unpack("<f", struct.pack("<f", value))[0]
            self.assertIsNotNone(got)
            self.assertAlmostEqual(got, expected, places=6)
        # Offset-aware decode
        buf = b"\x00" * 16 + esc.encode_xor_float(0.5, 0xCAFEBABE)
        self.assertAlmostEqual(esc.decode_xor_float(buf, 16), 0.5, places=6)
        self.assertIsNone(esc.decode_xor_float(buf, 0x100))
        self.assertEqual(esc.decode_xor_float(b"\x00" * 8, 0), 0.0)  # 0 bits = 0.0 is valid
        # Non-finite floats are rejected
        nan_bits = 0x7FC00000
        nan_raw = struct.pack("<Q", (0 << 32) | nan_bits)
        self.assertIsNone(esc.decode_xor_float(nan_raw, 0))

    def test_parse_fuel(self) -> None:
        slot = bytearray(esc.FUEL_SLOT_SIZE)
        slot[0x168:0x170] = esc.encode_xor_float(32.0)
        slot[0x188:0x190] = esc.encode_xor_float(28.42)
        slot[0x1A8:0x1B0] = esc.encode_xor_float(1.13)
        slot[0x1C8:0x1D0] = esc.encode_xor_float(0.63)
        struct.pack_into("<d", slot, 0x240, 0.0012)
        view = esc.parse_fuel(bytes(slot))
        self.assertIsNotNone(view)
        assert view is not None
        self.assertAlmostEqual(view.main_current, 28.42, places=4)
        self.assertAlmostEqual(view.main_capacity, 32.0, places=4)
        self.assertAlmostEqual(view.reservoir_current, 0.63, places=4)
        self.assertAlmostEqual(view.burn_rate, 0.0012, places=6)
        # Out-of-range fuel must be rejected
        bad = bytearray(slot)
        bad[0x188:0x190] = esc.encode_xor_float(99999.0)
        self.assertIsNone(esc.parse_fuel(bytes(bad)))

    def test_parse_defence(self) -> None:
        slot = bytearray(esc.DEF_SLOT_SIZE)
        slot[0x638:0x640] = esc.encode_xor_float(0.75)
        slot[0x658:0x660] = esc.encode_xor_float(412.5)
        struct.pack_into("<f", slot, 0x688, 1500.0)
        slot[0x698:0x6A0] = esc.encode_xor_float(0.97)
        view = esc.parse_defence(bytes(slot))
        self.assertIsNotNone(view)
        assert view is not None
        self.assertAlmostEqual(view.shield_ratio, 0.75, places=6)
        self.assertAlmostEqual(view.shield_max_mj, 412.5, places=4)
        self.assertAlmostEqual(view.hull_ratio, 0.97, places=5)
        self.assertAlmostEqual(view.hull_max, 1500.0, places=3)
        # Slight overshoot from float jitter clamps to 1.0
        slot[0x638:0x640] = esc.encode_xor_float(1.0002)
        view = esc.parse_defence(bytes(slot))
        assert view is not None
        self.assertEqual(view.shield_ratio, 1.0)
        # Wildly out-of-range ratio is rejected
        slot[0x638:0x640] = esc.encode_xor_float(3.5)
        view = esc.parse_defence(bytes(slot))
        assert view is not None
        self.assertIsNone(view.shield_ratio)

    def test_parse_status(self) -> None:
        slot = bytearray(esc.STATUS_READ_SIZE)
        flags = (1 << 0) | (1 << 3) | (1 << 16)
        for i in range(32):
            slot[esc.STATUS_FLAGS_BASE + i] = 1 if flags & (1 << i) else 0
        struct.pack_into("<f", slot, esc.STATUS_FUEL_MAIN_OFF, 28.42)
        struct.pack_into("<f", slot, esc.STATUS_FUEL_RES_OFF, 0.63)
        st = esc.parse_status(bytes(slot))
        self.assertIsNotNone(st)
        assert st is not None
        self.assertEqual(st.flags, flags)
        self.assertTrue(st.shields_up)
        self.assertAlmostEqual(st.fuel_main, 28.42, places=3)
        self.assertEqual(st.fuel_hint, (st.fuel_main, st.fuel_reservoir))
        # Zero fuel (e.g. on foot) yields no hint
        struct.pack_into("<f", slot, esc.STATUS_FUEL_MAIN_OFF, 0.0)
        struct.pack_into("<f", slot, esc.STATUS_FUEL_RES_OFF, 0.0)
        st = esc.parse_status(bytes(slot))
        assert st is not None
        self.assertIsNone(st.fuel_hint)


class ThresholdStateTests(unittest.TestCase):
    def make(self, **kw) -> esc.ThresholdState:
        defaults = dict(thresholds=(75.0, 50.0, 25.0), rearm_band=2.0, confirm_samples=2)
        defaults.update(kw)
        return esc.ThresholdState(**defaults)

    def feed(self, state: esc.ThresholdState, pct: float, count: int = 1) -> list[str]:
        out: list[str] = []
        for _ in range(count):
            out.extend(state.update(pct / 100.0))
        return out

    def test_basic_cascade(self) -> None:
        st = self.make()
        self.assertEqual(self.feed(st, 100), [])  # baseline
        self.assertEqual(self.feed(st, 74), [])
        self.assertEqual(self.feed(st, 74), ["Shields are at 75 percent"])
        self.assertEqual(self.feed(st, 73, 5), [])  # consumed
        self.assertEqual(self.feed(st, 49), [])
        self.assertEqual(self.feed(st, 49), ["Shields are at 50 percent"])
        self.assertEqual(self.feed(st, 24), [])
        self.assertEqual(self.feed(st, 24), ["Shields are at 25 percent"])
        self.assertEqual(self.feed(st, 0, 5), [])
        self.assertEqual(st.armed_list(), [])

    def test_hysteresis_requires_rearm_above_band(self) -> None:
        st = self.make()
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 74, 2), ["Shields are at 75 percent"])
        # Recovering to 76-77% is inside the 2% band -> still disarmed
        self.feed(st, 76, 3)
        self.assertEqual(self.feed(st, 74, 4), [])
        self.feed(st, 77, 1)
        self.assertEqual(self.feed(st, 74, 2), [])
        # Above 77% re-arms 75%, but only after confirm_samples (2) readings
        self.feed(st, 78, 1)
        self.assertNotIn(75.0, st.armed_list())
        self.assertEqual(self.feed(st, 74, 2), [])  # a single 78% spike did not re-arm
        self.feed(st, 78, 2)
        self.assertIn(75.0, st.armed_list())
        self.assertEqual(self.feed(st, 74, 2), ["Shields are at 75 percent"])

    def test_single_sample_flicker_ignored(self) -> None:
        st = self.make()
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 74), [])
        self.assertEqual(self.feed(st, 80), [])  # back above; pending reset
        self.assertEqual(self.feed(st, 74), [])
        self.assertEqual(self.feed(st, 74), ["Shields are at 75 percent"])

    def test_burst_crosses_several_thresholds_announces_lowest(self) -> None:
        st = self.make()
        self.feed(st, 95)
        self.assertEqual(self.feed(st, 40, 2), ["Shields are at 50 percent"])
        # Both 75 and 50 were consumed by the single burst; only 25 is still armed.
        self.assertEqual(st.armed_list(), [25.0])
        # Recovering to 70% re-arms 50 (needs > 52) but not 75 (needs > 77).
        self.feed(st, 70, 3)
        self.assertEqual(st.armed_list(), [50.0, 25.0])
        self.feed(st, 80, 1)
        self.assertEqual(st.armed_list(), [50.0, 25.0])  # one 80% sample is not enough
        self.feed(st, 80, 1)
        self.assertEqual(st.armed_list(), [75.0, 50.0, 25.0])

    def test_baseline_mid_fight_does_not_replay(self) -> None:
        st = self.make()
        self.assertEqual(self.feed(st, 60), [])  # baseline: only 50 and 25 armed
        self.assertEqual(sorted(st.armed_list(), reverse=True), [50.0, 25.0])
        self.assertEqual(self.feed(st, 49, 2), ["Shields are at 50 percent"])
        # 76% is inside the re-arm band (< 77%) -> 75 stays disarmed
        self.feed(st, 76, 2)
        self.assertEqual(self.feed(st, 74, 2), [])
        # 78% is above 75 + 2 -> 75 re-arms after confirm_samples and announces on the next drop
        self.feed(st, 78, 2)
        self.assertEqual(self.feed(st, 74, 2), ["Shields are at 75 percent"])

    def test_confirm_samples_one(self) -> None:
        st = self.make(confirm_samples=1)
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 74), ["Shields are at 75 percent"])

    def test_announce_down_and_rearm(self) -> None:
        st = self.make(announce_down=True, down_epsilon=0.5)
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 70, 2), ["Shields are at 75 percent"])
        self.assertEqual(self.feed(st, 49, 2), ["Shields are at 50 percent"])
        self.assertEqual(self.feed(st, 0, 2), ["Shields are at 25 percent", "Shields down"])
        self.assertEqual(self.feed(st, 0, 3), [])
        self.feed(st, 2, 2)  # below 0.5 + 2.0 = 2.5% -> not re-armed
        self.assertEqual(self.feed(st, 0, 2), [])
        self.feed(st, 3, 2)
        self.assertEqual(self.feed(st, 0, 2), ["Shields down"])

    def test_custom_phrase(self) -> None:
        st = self.make(phrase="Warning, shield at {pct} percent", thresholds=(80.5, 30.0))
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 80, 2), ["Warning, shield at 80.5 percent"])
        self.assertEqual(self.feed(st, 29, 2), ["Warning, shield at 30 percent"])


def _default_state(**kw) -> esc.ThresholdState:
    raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
    if kw:
        raw.update(kw)
    return esc.make_state(esc.validate_config(raw))


class WarningRecoveryTests(unittest.TestCase):
    def feed(self, state: esc.ThresholdState, *values: float, count: int = 2) -> list[str]:
        out: list[str] = []
        for pct in values:
            for _ in range(count):
                out.extend(state.update(pct / 100.0))
        return out

    def test_default_phrase_table(self) -> None:
        st = _default_state()
        self.assertEqual(st.all_phrases(), [
            "Shields are at 90 percent",
            "Shields are at 80 percent",
            "Shields are at 70 percent",
            "Shields are at 60 percent",
            "Shields are at 50 percent",
            "Shields are at 40 percent",
            "Shields are at 30 percent",
            "Shields are at 20 percent",
            "Shields are at 10 percent",
            "Hull is at 90 percent",
            "Hull is at 80 percent",
            "Hull is at 70 percent",
            "Hull is at 60 percent",
            "Hull is at 50 percent",
            "Hull is at 40 percent",
            "Hull is at 30 percent",
            "Hull is at 20 percent",
            "Hull is at 10 percent",
            "Shields restored to 25 percent.",
            "Shields restored to 50 percent.",
            "Shields restored to 75 percent.",
            "Shields fully restored.",
        ])

    def test_full_downward_ladder(self) -> None:
        st = _default_state()
        self.assertEqual(self.feed(st, 100), [])  # baseline
        self.assertEqual(self.feed(st, 84), ["Shields are at 90 percent"])
        self.assertEqual(self.feed(st, 74), ["Shields are at 80 percent"])
        self.assertEqual(self.feed(st, 64), ["Shields are at 70 percent"])
        self.assertEqual(self.feed(st, 54), ["Shields are at 60 percent"])
        self.assertEqual(self.feed(st, 44), ["Shields are at 50 percent"])
        self.assertEqual(self.feed(st, 34), ["Shields are at 40 percent"])
        self.assertEqual(self.feed(st, 24), ["Shields are at 30 percent"])
        self.assertEqual(self.feed(st, 14), ["Shields are at 20 percent"])
        self.assertEqual(self.feed(st, 4), ["Shields are at 10 percent"])
        self.assertEqual(self.feed(st, 0.0), [])
        self.assertEqual(self.feed(st, 0.0, count=4), [])
        self.assertEqual(st.armed_list(), [])

    def test_default_decile_callouts_and_hysteresis(self) -> None:
        st = _default_state()
        self.assertEqual(st.thresholds, (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertEqual(st.phrase_for(90.0), "Shields are at 90 percent")
        self.assertEqual(st.phrase_for(10.0), "Shields are at 10 percent")
        self.assertEqual(st.update_announcements(1.0), [])
        # One sample is pending; the second confirms the 90% warning.
        self.assertEqual(st.update_announcements(0.89), [])
        anns = st.update_announcements(0.89)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Shields are at 90 percent", esc.ANNOUNCE_SHIELD_WARNING)])
        # 80% stays armed independently and fires at 79%.
        self.assertEqual(st.update_announcements(0.79), [])
        anns = st.update_announcements(0.79)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Shields are at 80 percent", esc.ANNOUNCE_SHIELD_WARNING)])
        # 70% was not consumed by the 79% crossing and stays armed.
        self.assertIn(70.0, st.armed_list())
        # Hysteresis: 80 re-arms only above 82, confirmed over two polls.
        self.assertEqual(st.update(0.81), [])
        self.assertEqual(st.update(0.81), [])
        self.assertEqual(st.update(0.79), [])
        self.assertEqual(st.update(0.79), [])
        self.assertEqual(st.update(0.825), [])
        self.assertEqual(st.update(0.825), [])
        self.assertEqual(st.update(0.79), [])
        self.assertEqual(st.update(0.79), ["Shields are at 80 percent"])
        # Hysteresis: 90 re-arms only above 92.
        self.assertEqual(st.update(0.91), [])
        self.assertEqual(st.update(0.91), [])
        self.assertEqual(st.update(0.89), [])
        self.assertEqual(st.update(0.89), [])
        self.assertEqual(st.update(0.925), [])
        self.assertEqual(st.update(0.925), [])
        self.assertEqual(st.update(0.89), [])
        self.assertEqual(st.update(0.89), ["Shields are at 90 percent"])

    def test_default_decile_burst_announces_lowest_crossed(self) -> None:
        st = _default_state()
        self.assertEqual(self.feed(st, 100), [])
        # 75% crosses 90 and 80 together: only the lowest (80%) speaks,
        # and 70% remains armed for the next confirmed drop.
        self.assertEqual(self.feed(st, 75), ["Shields are at 80 percent"])
        self.assertNotIn(90.0, st.armed_list())
        self.assertNotIn(80.0, st.armed_list())
        self.assertIn(70.0, st.armed_list())
        self.assertEqual(self.feed(st, 69), ["Shields are at 70 percent"])
        # A burst straight to zero announces only the lowest callout (10%).
        st2 = _default_state()
        self.assertEqual(self.feed(st2, 100), [])
        self.assertEqual(self.feed(st2, 0), ["Shields are at 10 percent"])
        self.assertEqual(st2.armed_list(), [])

    def test_recovery_callouts(self) -> None:
        st = _default_state()
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 0.0), ["Shields are at 10 percent"])
        self.assertEqual(st.recovery_armed_list(), [100.0, 75.0, 50.0, 25.0])
        self.assertEqual(self.feed(st, 20.0), [])
        self.assertEqual(self.feed(st, 25.0), ["Shields restored to 25 percent."])
        self.assertEqual(self.feed(st, 25.5, count=3), [])
        self.assertEqual(self.feed(st, 50.0), ["Shields restored to 50 percent."])
        self.assertEqual(self.feed(st, 75.0), ["Shields restored to 75 percent."])
        self.assertEqual(self.feed(st, 99.0, count=3), [])
        self.assertEqual(self.feed(st, 100.0), ["Shields fully restored."])
        self.assertEqual(self.feed(st, 100.0, count=4), [])
        self.assertEqual(st.recovery_armed_list(), [])

    def test_burst_to_zero_speaks_lowest_callout_only(self) -> None:
        st = _default_state()
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 0.0), ["Shields are at 10 percent"])
        self.assertEqual(st.armed_list(), [])
        # regen re-arms the downward thresholds along the way (10% re-arms above 12%)
        self.feed(st, 12.5, count=2)
        self.assertEqual(st.armed_list(), [10.0])
        self.feed(st, 100.0, count=2)
        self.assertEqual(st.armed_list(), list(st.thresholds))

    def test_recovery_hysteresis(self) -> None:
        st = _default_state()
        self.feed(st, 100)
        self.assertEqual(self.feed(st, 69.0), ["Shields are at 70 percent"])
        self.assertEqual(self.feed(st, 75.0), ["Shields restored to 75 percent."])
        # bouncing around 75 (inside the 2% band) does not repeat the callout
        self.assertEqual(self.feed(st, 74.5, count=3), [])
        self.assertEqual(self.feed(st, 75.2, count=3), [])
        self.feed(st, 72.5, count=2)  # below 75 - 2 for confirm_samples -> recovery 75 re-arms
        self.assertEqual(self.feed(st, 75.5), ["Shields restored to 75 percent."])

    def test_recovery_top_epsilon(self) -> None:
        st = _default_state()
        self.feed(st, 100)
        self.feed(st, 97.0)  # arms recovery 100 (below 98)
        self.assertEqual(self.feed(st, 99.96), ["Shields fully restored."])

    def test_baseline_mid_fight_recovery_arming(self) -> None:
        st = _default_state()
        self.feed(st, 60.0)  # baseline
        self.assertEqual(st.recovery_armed_list(), [100.0, 75.0])
        self.assertEqual(st.armed_text(), "50, 40, 30, 20, 10")
        self.assertEqual(st.recovery_armed_text(), "100, 75")
        self.assertEqual(self.feed(st, 75.0), ["Shields restored to 75 percent."])
        self.assertEqual(self.feed(st, 100.0), ["Shields fully restored."])

    def test_compact_armed_text(self) -> None:
        st = _default_state()
        self.feed(st, 100.0)
        self.assertEqual(st.armed_text(), "90, 80, 70, 60, 50, 40, 30, 20, 10")
        self.assertEqual(st.recovery_armed_text(), "(none)")
        self.feed(st, 0.0)
        self.assertEqual(st.armed_text(), "(none)")
        self.assertEqual(st.recovery_armed_text(), "100, 75, 50, 25")

    def test_custom_phrase_override_and_fallback(self) -> None:
        st = _default_state(phrases={"25": "Critical! {pct} percent"})
        self.assertEqual(st.phrase_for(25.0), "Critical! 25 percent")
        self.assertEqual(st.phrase_for(50.0), "Shields are at 50 percent")
        self.assertEqual(st.phrase_for(33.0), "Shields are at 33 percent")

    def test_recovery_disabled_when_empty(self) -> None:
        st = _default_state(recovery_thresholds=[])
        self.feed(st, 100.0)
        self.assertEqual(self.feed(st, 0.0), ["Shields are at 10 percent"])
        self.assertEqual(self.feed(st, 50.0), [])
        self.assertEqual(self.feed(st, 100.0), [])
        self.assertEqual(st.recovery_thresholds, ())

    def test_status_line_shows_recovery(self) -> None:
        class _Tracker:
            live_status = None
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        sample = esc.ShieldSample(entity=1, slot_addr=2, ratio=1.0, hull_ratio=1.0,
                                  shield_max_mj=100.0, hull_max=100.0, timestamp=0.0)
        line = esc.format_status_line(sample, _Tracker(), st)
        self.assertIn("armed: 90, 80, 70, 60, 50, 40, 30, 20, 10", line)
        self.assertIn("hull armed: 90, 80, 70, 60, 50, 40, 30, 20, 10", line)
        self.assertIn("restore armed: (none)", line)


class HullAlertTests(unittest.TestCase):
    def feed_hull(self, state: esc.ThresholdState, *values: float, count: int = 2) -> list[str]:
        out: list[str] = []
        for pct in values:
            for _ in range(count):
                out.extend(state.update_hull(pct / 100.0))
        return out

    def test_hull_defaults_and_armed_text(self) -> None:
        st = _default_state()
        self.assertEqual(st.hull_thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertEqual(st.hull_phrase_for(90.0), "Hull is at 90 percent")
        self.assertEqual(st.hull_phrase_for(50.0), "Hull is at 50 percent")
        self.assertEqual(st.hull_phrase_for(10.0), "Hull is at 10 percent")
        self.assertEqual(esc.DEFAULT_HULL_PHRASES, {})
        st.baseline(1.0, hull_ratio=1.0)
        self.assertTrue(st.hull_baselined)
        self.assertEqual(st.hull_armed_text(), "90, 80, 70, 60, 50, 40, 30, 20, 10")

    def test_hull_downward_cascade(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st, 89), ["Hull is at 90 percent"])
        self.assertEqual(self.feed_hull(st, 79), ["Hull is at 80 percent"])
        self.assertEqual(self.feed_hull(st, 69), ["Hull is at 70 percent"])
        self.assertEqual(self.feed_hull(st, 59), ["Hull is at 60 percent"])
        self.assertEqual(self.feed_hull(st, 49), ["Hull is at 50 percent"])
        self.assertEqual(self.feed_hull(st, 39), ["Hull is at 40 percent"])
        self.assertEqual(self.feed_hull(st, 29), ["Hull is at 30 percent"])
        self.assertEqual(self.feed_hull(st, 19), ["Hull is at 20 percent"])
        self.assertEqual(self.feed_hull(st, 9), ["Hull is at 10 percent"])
        self.assertEqual(self.feed_hull(st, 4.5, 4.5, 4.5), [])
        self.assertEqual(st.hull_armed_list(), [])

    def test_hull_burst_crosses_several_announces_lowest(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st, 49), ["Hull is at 50 percent"])
        # 90..50 were consumed by the same burst; 40..10 remain armed.
        self.assertEqual(st.hull_armed_list(), [40.0, 30.0, 20.0, 10.0])
        self.assertEqual(self.feed_hull(st, 4), ["Hull is at 10 percent"])
        self.assertEqual(st.hull_armed_list(), [])

    def test_hull_single_sample_flicker_ignored(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st, 89, count=1), [])
        self.assertEqual(self.feed_hull(st, 95, count=1), [])  # back up; pending reset
        self.assertEqual(self.feed_hull(st, 89, count=1), [])
        self.assertEqual(self.feed_hull(st, 89, count=1), ["Hull is at 90 percent"])

    def test_hull_hysteresis_and_repair_rearm(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st, 89), ["Hull is at 90 percent"])
        # Bouncing around 90 inside the 2-point band does not repeat the callout.
        self.assertEqual(self.feed_hull(st, 91, 90, 91, 89), [])
        # Exactly 92.0 is not above 90 + 2; only a repair past the band re-arms.
        self.assertEqual(self.feed_hull(st, 92), [])
        self.assertEqual(self.feed_hull(st, 89), [])
        self.assertEqual(self.feed_hull(st, 92.5), [])
        self.assertIn(90.0, st.hull_armed_list())
        self.assertEqual(self.feed_hull(st, 89), ["Hull is at 90 percent"])

    def test_hull_baseline_mid_fight_is_silent(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=0.6)
        self.assertEqual(st.hull_armed_list(), [50.0, 40.0, 30.0, 20.0, 10.0])
        self.assertEqual(st.hull_armed_text(), "50, 40, 30, 20, 10")
        self.assertEqual(self.feed_hull(st, 60, 70, 76), [])
        self.assertEqual(self.feed_hull(st, 49), ["Hull is at 50 percent"])

    def test_hull_missing_ratio_baselines_on_first_valid_value(self) -> None:
        st = _default_state()
        st.baseline(1.0)  # hull unreadable at lock time
        self.assertFalse(st.hull_baselined)
        self.assertEqual(st.update_hull(None), [])
        self.assertFalse(st.hull_baselined)
        self.assertEqual(st.update_hull(0.6), [])  # silent hull baseline
        self.assertTrue(st.hull_baselined)
        self.assertEqual(st.hull_armed_list(), [50.0, 40.0, 30.0, 20.0, 10.0])
        self.assertEqual(st.update_hull(None), [])
        self.assertEqual(self.feed_hull(st, 49), ["Hull is at 50 percent"])
        # reset() clears the hull baseline too (game exit / relock)
        st.reset()
        self.assertFalse(st.hull_baselined)
        self.assertEqual(st.hull_armed_list(), [])

    def test_hull_and_shields_are_independent(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st, 89), ["Hull is at 90 percent"])
        self.assertEqual(st.armed_list(), list(st.thresholds))  # shields untouched
        self.assertTrue(st.baselined)
        out: list[str] = []
        for _ in range(2):
            out.extend(st.update(0.74))
        self.assertEqual(out, ["Shields are at 80 percent"])
        self.assertEqual(st.hull_armed_list(),
                         [80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0])  # hull untouched

    def test_hull_custom_phrases_and_disable(self) -> None:
        st = _default_state(hull_thresholds=[60, 25], hull_phrase="Hull integrity {pct} percent",
                            hull_phrases={"25": "Critical hull damage at {pct} percent."})
        self.assertEqual(st.hull_thresholds, (60.0, 25.0))
        self.assertEqual(st.hull_phrase_for(60.0), "Hull integrity 60 percent")
        self.assertEqual(st.hull_phrase_for(25.0), "Critical hull damage at 25 percent.")
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st, 59), ["Hull integrity 60 percent"])
        self.assertEqual(self.feed_hull(st, 24), ["Critical hull damage at 25 percent."])
        off = _default_state(hull_thresholds=[])
        off.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(off, 74, 49, 24, 4), [])
        self.assertFalse(any(p.startswith("Hull ") for p in off.all_phrases()))
        # shield-plus-hull phrases are pre-rendered; burst at 100->40 announces 50 only
        st2 = _default_state(hull_thresholds=[95, 50, 25])
        st2.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(self.feed_hull(st2, 40),
                         ["Hull is at 50 percent"])

    def test_hull_phrase_threshold_helper(self) -> None:
        st = _default_state()
        self.assertEqual(esc._hull_phrase_threshold(
            st, "Hull is at 50 percent"), 50.0)
        self.assertEqual(esc._hull_phrase_threshold(st, "Hull is at 90 percent"), 90.0)
        self.assertIsNone(esc._hull_phrase_threshold(st, "Shields are at 90 percent"))
        self.assertIsNone(esc._hull_phrase_threshold(st, "nope"))


class MemoryReaderTests(unittest.TestCase):
    def test_locks_player_not_npc(self) -> None:
        world = World().build()
        tracker = make_tracker(world)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.entity, world.player_entity)
        self.assertAlmostEqual(sample.ratio, 0.823, places=5)
        self.assertAlmostEqual(sample.hull_ratio, 0.97, places=5)
        self.assertAlmostEqual(sample.shield_max_mj, 412.5, places=3)
        self.assertAlmostEqual(sample.hull_max, 1500.0, places=3)
        self.assertEqual(sample.slot_addr, world.def_slab + 0x700)
        # Live StatusManager probe fed the fuel hint and flags
        self.assertIsNotNone(tracker.live_status)
        assert tracker.live_status is not None
        self.assertTrue(tracker.live_status.shields_up)
        self.assertAlmostEqual(tracker.live_status.fuel_main, 28.42, places=3)

    def test_live_status_slot_can_move_past_slot_zero(self) -> None:
        world = World().build()
        # Move the StatusManager instance from +0x80 to +0x6a8 like after a system jump.
        mem = world.mem
        old = bytes(mem.regions[world.status_slab][0x80:0x80 + esc.STATUS_READ_SIZE])
        mem.write(world.status_slab + 0x80, b"\x00" * esc.STATUS_READ_SIZE)
        mem.write(world.status_slab + 0x6A8, old)
        tracker = make_tracker(world)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        self.assertIsNotNone(tracker.live_status)
        self.assertEqual(tracker._status_slot, world.status_slab + 0x6A8)

    def test_docked_equal_burn_resolved_by_status_hint(self) -> None:
        world = World().build()
        world.fuel_slot(world.fuel_slab, 0x500, world.player_entity, main_cur=28.42,
                        main_cap=32.0, res_cur=0.63, res_cap=1.13, burn=0.0)
        tracker = make_tracker(world)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.entity, world.player_entity)

    def test_ambiguous_fuel_without_any_hint_waits(self) -> None:
        world = World().build(with_status=False)
        world.fuel_slot(world.fuel_slab, 0x500, world.player_entity, main_cur=28.42,
                        main_cap=32.0, res_cur=0.63, res_cap=1.13, burn=0.0)
        tracker = make_tracker(world)
        self.assertIsNone(tracker.poll())
        self.assertIn("FuelManager candidates", tracker._lock_problem)
        # Once a status hint arrives, the player ship is identified immediately.
        sample = tracker.poll((28.42, 0.63))
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.entity, world.player_entity)

    def test_sole_defence_candidate_fallback(self) -> None:
        world = World().build(with_fuel=False, with_status=False)
        tracker = make_tracker(world)
        # Defence slab currently holds two valid candidates -> must not guess.
        self.assertIsNone(tracker.poll())
        self.assertIn("DefenceSystem fallback also has 2 candidates", tracker._lock_problem)
        # Remove the NPC slot -> exactly one valid candidate remains -> fallback lock.
        world.mem.write(world.def_slab + 0x80, b"\x00" * 8)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.entity, world.player_entity)
        self.assertAlmostEqual(sample.ratio, 0.823, places=5)

    def test_tied_fuel_matches_never_select_first_ship_or_use_fallback(self) -> None:
        world = World().build()
        world.fuel_slot(world.fuel_slab, 0x80, world.npc_entity, main_cur=28.42,
                        res_cur=0.63, burn=0.0004)
        tracker = make_tracker(world)
        self.assertIsNone(tracker.poll())
        self.assertIn("tie", tracker._lock_problem)

        # Only the NPC's DefenceSystem is ready, which cannot break the tie.
        world.mem.write(world.def_slab + 0x700, b"\x00" * 8)
        self.assertIsNone(tracker.poll())
        world.def_slot(world.def_slab, 0x700, world.player_entity, shield=0.823)
        world.fuel_slot(world.fuel_slab, 0x80, world.npc_entity, main_cur=12.0,
                        res_cur=0.63, burn=0.0004)
        self.assertEqual(tracker.poll().entity, world.player_entity)

    def test_provisional_defence_lock_is_corrected_when_fuel_appears(self) -> None:
        world = World().build(with_fuel=False)
        world.mem.write(world.def_slab + 0x700, b"\x00" * 8)
        tracker = make_tracker(world)
        self.assertEqual(tracker.poll().entity, world.npc_entity)

        world.fuel_slab = world._new_slab()
        world._attach_anchor(ANCHOR_FUEL, world.fuel_slab)
        world.fuel_slot(world.fuel_slab, 0x500, world.player_entity, main_cur=28.42,
                        res_cur=0.63, burn=0.0004)
        world.def_slot(world.def_slab, 0x700, world.player_entity, shield=0.823)
        self.assertIsNone(tracker.poll(), "Must stop returning the provisional ship immediately")
        self.assertEqual(tracker.poll().entity, world.player_entity)

    def test_poll_reflects_live_changes(self) -> None:
        world = World().build()
        tracker = make_tracker(world)
        self.assertIsNotNone(tracker.poll())
        world.def_slot(world.def_slab, 0x700, world.player_entity, shield=0.74, hull=0.9)
        sample = tracker.poll()
        assert sample is not None
        self.assertAlmostEqual(sample.ratio, 0.74, places=5)
        self.assertAlmostEqual(sample.hull_ratio, 0.90, places=5)

    def test_vtable_corruption_triggers_relock(self) -> None:
        world = World().build()
        tracker = make_tracker(world)
        self.assertIsNotNone(tracker.poll())
        old_slot = world.def_slab + 0x700
        # Corrupt the vtable pointer with no other valid slot -> lock drops, sample None.
        world.mem.write(old_slot, struct.pack("<Q", 0x1234))
        self.assertIsNone(tracker.poll())
        self.assertFalse(tracker.locked)
        # A replacement slot appears -> next poll relocks onto it.
        world.def_slot(world.def_slab, 0x3000, world.player_entity, shield=0.61)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertAlmostEqual(sample.ratio, 0.61, places=5)
        self.assertEqual(sample.slot_addr, world.def_slab + 0x3000)
        # If the locked slot breaks while another valid slot exists, relock happens in the same poll.
        world.mem.write(world.def_slab + 0x3000, struct.pack("<Q", 0x1234))
        world.def_slot(world.def_slab, 0x3800, world.player_entity, shield=0.42)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertAlmostEqual(sample.ratio, 0.42, places=5)
        self.assertEqual(sample.slot_addr, world.def_slab + 0x3800)

    def test_entity_change_relocks_and_reports_new_entity(self) -> None:
        world = World().build()
        tracker = make_tracker(world)
        first = tracker.poll()
        assert first is not None
        self.assertEqual(first.entity, world.player_entity)
        # Simulate a ship swap: player's FuelManager and DefenceSystem slots get a new entity.
        new_entity = 0x1F2000ABCD0
        world.player_entity = new_entity
        world.fuel_slot(world.fuel_slab, 0x500, new_entity, main_cur=28.42,
                        main_cap=32.0, res_cur=0.63, res_cap=1.13, burn=0.0004)
        self.assertIsNone(tracker.poll())  # fuel validation sees entity mismatch
        self.assertFalse(tracker.locked)
        world.def_slot(world.def_slab, 0x700, new_entity, shield=1.0, hull=1.0)
        second = tracker.poll()
        self.assertIsNotNone(second)
        assert second is not None
        self.assertEqual(second.entity, new_entity)
        self.assertAlmostEqual(second.ratio, 1.0, places=5)

    def test_fuel_mismatch_vs_live_status_invalidates(self) -> None:
        world = World().build()
        logs: list[str] = []
        tracker = esc.ShieldMemoryReader(world.mem, BUILD, log_info=logs.append)
        tracker.RELOCK_INTERVAL_S = 0.0
        tracker.fuel_check_interval_s = 0.0
        self.assertIsNotNone(tracker.poll())
        # Live status now reports a different player fuel than the locked FuelManager slot.
        world.status_slot(world.status_slab, 0x80, fuel_main=5.0, fuel_res=0.10,
                          flags=(1 << 3))
        world.fuel_slot(world.fuel_slab, 0x500, world.player_entity, main_cur=28.42,
                        main_cap=32.0, res_cur=0.63, res_cap=1.13, burn=0.0)
        world.fuel_slot(world.fuel_slab, 0x80, world.npc_entity, main_cur=12.0,
                        main_cap=16.0, res_cur=0.2, burn=0.0)
        self.assertIsNone(tracker.poll())
        self.assertFalse(tracker.locked)
        self.assertTrue(any("no longer matches" in m for m in logs), logs)
        # Update the player's FuelManager fuel to match the new live value -> relocks.
        world.fuel_slot(world.fuel_slab, 0x500, world.player_entity, main_cur=5.0,
                        main_cap=32.0, res_cur=0.10, res_cap=1.13, burn=0.0)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.entity, world.player_entity)

    def test_journal_relock_clears_lock_but_keeps_entity_for_comparison(self) -> None:
        world = World().build()
        tracker = make_tracker(world)
        sample = tracker.poll()
        assert sample is not None
        tracker.request_relock("journal Loadout")
        self.assertFalse(tracker.locked)
        self.assertEqual(tracker.entity, world.player_entity)  # main can detect same/new entity
        again = tracker.poll()
        self.assertIsNotNone(again)

    def test_slab_short_header_size_limits_scan(self) -> None:
        world = World().build(with_fuel=False, with_defence=False, with_status=False)
        world.def_slab = world._new_slab()
        world.mem.write(world.def_slab + 0x48, struct.pack("<Q", 0x1000))
        world._attach_anchor(ANCHOR_DEF, world.def_slab)
        world.def_slot(world.def_slab, 0x80, world.player_entity, shield=0.55)
        # Slot past the declared 0x1000 slab size must not be considered.
        world.def_slot(world.def_slab, 0x2000, 0x1F200020000, shield=0.99)
        tracker = make_tracker(world)
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertAlmostEqual(sample.ratio, 0.55, places=5)
        self.assertEqual(sample.entity, world.player_entity)


    def test_lock_problem_logging_is_throttled(self) -> None:
        logs: list[str] = []
        tracker = esc.ShieldMemoryReader(object(), BUILD, log_info=logs.append)
        tracker._note_problem("first problem")
        self.assertEqual(len(logs), 1)
        self.assertIn("first problem", logs[0])
        # alternating messages within the minimum interval must not flood the log
        for _ in range(20):
            tracker._note_problem("second problem")
            tracker._note_problem("first problem")
        self.assertEqual(len(logs), 1)
        # after the minimum interval a changed message is logged again
        tracker._lock_problem_at -= tracker.LOCK_PROBLEM_MIN_INTERVAL_S + 0.1
        tracker._note_problem("second problem")
        self.assertEqual(len(logs), 2)
        self.assertIn("second problem", logs[1])
        # the same message only repeats after LOCK_RELOG_S
        tracker._lock_problem_at -= 1.0
        tracker._note_problem("second problem")
        self.assertEqual(len(logs), 2)
        tracker._lock_problem_at -= tracker.LOCK_RELOG_S
        tracker._note_problem("second problem")
        self.assertEqual(len(logs), 3)


class WatcherTests(unittest.TestCase):
    def test_status_json_and_journal_tail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "Status.json").write_text(json.dumps({
                "timestamp": "2026-12-24T00:00:00Z", "event": "Status",
                "Flags": 9, "Fuel": {"FuelMain": 28.42, "FuelReservoir": 0.63},
            }), encoding="utf-8")
            journal = d / "Journal.2026-12-24T000000.01.log"
            journal.write_text('{"timestamp":"t","event":"Loadout","Ship":"krait_mkii"}\n', encoding="utf-8")
            watcher = esc.StatusWatcher(d)
            st = watcher.read_status()
            self.assertIsNotNone(st)
            assert st is not None
            self.assertEqual(st["Flags"], 9)
            self.assertEqual(watcher.status_flags(), 9)
            self.assertEqual(watcher.status_fuel_hint(), (28.42, 0.63))
            # First journal poll only positions at EOF (history is not replayed)
            self.assertEqual(watcher.poll_journal(), [])
            with open(journal, "a", encoding="utf-8") as fh:
                fh.write('{"event":"ShieldState","ShieldsUp":false}\n')
                fh.write('{"event":"Loadout","Ship":"python"}\n')
                fh.write('{"event":"HullDamage","Health":0.5')  # partial line
            events = watcher.poll_journal()
            self.assertEqual([e["event"] for e in events], ["ShieldState", "Loadout"])
            # Completing the partial line yields the HullDamage event
            with open(journal, "a", encoding="utf-8") as fh:
                fh.write(',"PlayerPilot":true}\n')
            events = watcher.poll_journal()
            self.assertEqual([e["event"] for e in events], ["HullDamage"])
            self.assertEqual(events[0]["Health"], 0.5)
            # A new journal file switches over and is read from the start
            new_journal = d / "Journal.2026-12-24T010000.01.log"
            new_journal.write_text('{"event":"Resurrect"}\n', encoding="utf-8")
            events = watcher.poll_journal()
            self.assertEqual([e["event"] for e in events], ["Resurrect"])

    def test_stale_status_json_has_no_fuel_hint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            p = d / "Status.json"
            p.write_text(json.dumps({"Flags": 0, "Fuel": {"FuelMain": 20.0, "FuelReservoir": 0.5}}),
                         encoding="utf-8")
            old = time.time() - 60
            import os
            os.utime(p, (old, old))
            watcher = esc.StatusWatcher(d)
            watcher.read_status()
            self.assertIsNone(watcher.status_fuel_hint())


class ConfigAndCliTests(unittest.TestCase):
    def test_validate_defaults(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertEqual(cfg.recovery_thresholds, (100.0, 75.0, 50.0, 25.0))
        self.assertEqual(cfg.phrases[90.0], "Shields are at 90 percent")
        self.assertEqual(cfg.phrases[80.0], "Shields are at 80 percent")
        self.assertEqual(cfg.phrases[50.0], "Shields are at 50 percent")
        self.assertEqual(cfg.phrases[10.0], "Shields are at 10 percent")
        self.assertEqual(cfg.phrase, "Shields are at {pct} percent")
        self.assertEqual(cfg.recovery_phrases[100.0], "Shields fully restored.")
        self.assertEqual(cfg.hull_thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertEqual(cfg.hull_phrase, "Hull is at {pct} percent")
        self.assertEqual(cfg.hull_phrases, {})
        self.assertEqual(cfg.confirm_samples, 2)
        self.assertTrue(cfg.tts_enabled)
        self.assertTrue(cfg.tts_drop_stale)

    def test_thresholds_sorted_and_deduped(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["thresholds"] = [50, 90, 75, 50, 25.5]
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.thresholds, (90.0, 75.0, 50.0, 25.5))
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["thresholds"] = [0, 5]
        raw["recovery_thresholds"] = [25, 100, 100, 50]
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.thresholds, (5.0, 0.0))
        self.assertEqual(cfg.recovery_thresholds, (100.0, 50.0, 25.0))
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["recovery_thresholds"] = []
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.recovery_thresholds, ())

    def test_hull_config_sorted_and_empty(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["hull_thresholds"] = [50, 80, 50, 25.5]
        raw["hull_phrases"] = {"50": "Half hull!"}
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.hull_thresholds, (80.0, 50.0, 25.5))
        self.assertEqual(cfg.hull_phrases, {50.0: "Half hull!"})
        raw["hull_thresholds"] = []
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.hull_thresholds, ())
        # old configs without hull keys merge onto the built-in hull defaults
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        for key in ("hull_thresholds", "hull_phrase", "hull_phrases"):
            del raw[key]
        merged = esc._deep_merge(json.loads(json.dumps(esc.DEFAULT_CONFIG)), raw)
        cfg = esc.validate_config(merged)
        self.assertEqual(cfg.hull_thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertEqual(esc.make_state(cfg).hull_armed_text(), "(none)")

    def test_invalid_configs_rejected(self) -> None:
        for mutate in (
            lambda r: r.__setitem__("thresholds", []),
            lambda r: r.__setitem__("thresholds", [100]),
            lambda r: r.__setitem__("thresholds", [-5]),
            lambda r: r.__setitem__("rearm_band", -1),
            lambda r: r.__setitem__("confirm_samples", 0),
            lambda r: r["tts"].__setitem__("volume", 150),
            lambda r: r["tts"].__setitem__("rate", 20),
            lambda r: r["tts"].__setitem__("drop_stale", "yes"),
            lambda r: r.__setitem__("phrase", "{nope}"),
            lambda r: r.__setitem__("recovery_phrase", "{nope}"),
            lambda r: r.__setitem__("recovery_thresholds", [101]),
            lambda r: r.__setitem__("recovery_thresholds", [-1]),
            lambda r: r.__setitem__("phrases", {"abc": "x"}),
            lambda r: r.__setitem__("phrases", {"25": ""}),
            lambda r: r.__setitem__("phrases", {"101": "x"}),
            lambda r: r.__setitem__("phrases", {"25": "{nope}"}),
            lambda r: r.__setitem__("hull_thresholds", "75"),
            lambda r: r.__setitem__("hull_thresholds", [100]),
            lambda r: r.__setitem__("hull_thresholds", [-1]),
            lambda r: r.__setitem__("hull_thresholds", [True]),
            lambda r: r.__setitem__("hull_phrase", ""),
            lambda r: r.__setitem__("hull_phrase", "{nope}"),
            lambda r: r.__setitem__("hull_phrases", "x"),
            lambda r: r.__setitem__("hull_phrases", {"abc": "x"}),
            lambda r: r.__setitem__("hull_phrases", {"25": ""}),
            lambda r: r.__setitem__("hull_phrases", {"101": "x"}),
            lambda r: r.__setitem__("hull_phrases", {"25": "{nope}"}),
        ):
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            mutate(raw)
            with self.assertRaises(esc.ConfigError):
                esc.validate_config(raw)

    def test_non_finite_int_config_rejected(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            raw["confirm_samples"] = bad
            with self.assertRaises(esc.ConfigError):
                esc.validate_config(raw)
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            raw["hud"]["margin_x"] = bad
            with self.assertRaises(esc.ConfigError):
                esc.validate_config(raw)

    def test_simulate_spec_parser(self) -> None:
        ratios = esc.parse_simulate_spec("100, 74*3, 0*2")
        self.assertEqual(len(ratios), 6)
        self.assertEqual(ratios[0], 1.0)
        self.assertEqual(ratios[1:4], [0.74, 0.74, 0.74])
        self.assertEqual(ratios[4:], [0.0, 0.0])
        with self.assertRaises(ValueError):
            esc.parse_simulate_spec("101")
        with self.assertRaises(ValueError):
            esc.parse_simulate_spec("50*0")
        with self.assertRaises(ValueError):
            esc.parse_simulate_spec("")

    def test_simulate_cli_runs_without_game(self) -> None:
        import io
        from contextlib import redirect_stdout
        # Pin the test to the built-in defaults so a user-edited config.json
        # cannot change what this test expects.
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "defaults.json"
            cfg_path.write_text(json.dumps(esc.DEFAULT_CONFIG), encoding="utf-8")
            common = ["--config", str(cfg_path), "--no-tts"]

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = esc.main(["--simulate",
                               "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2", *common])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            for pct in (90, 80, 70, 60, 50, 40, 30, 20, 10):
                self.assertIn(f'SPEAK: "Shields are at {pct} percent"', out)
            self.assertNotIn("Warning", out)
            self.assertNotIn("offline", out)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = esc.main(["--simulate", "100,49*2,19*2,9*2,25*2,50*2,75*2,100*2", *common])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn('SPEAK: "Shields are at 50 percent"', out)
            self.assertIn('SPEAK: "Shields are at 20 percent"', out)
            self.assertIn('SPEAK: "Shields are at 10 percent"', out)
            self.assertIn('SPEAK: "Shields restored to 25 percent."', out)
            self.assertIn('SPEAK: "Shields restored to 50 percent."', out)
            self.assertIn('SPEAK: "Shields restored to 75 percent."', out)
            self.assertIn('SPEAK: "Shields fully restored."', out)

    def test_simulate_hull_cli_runs_without_game(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "defaults.json"
            cfg_path.write_text(json.dumps(esc.DEFAULT_CONFIG), encoding="utf-8")
            common = ["--config", str(cfg_path), "--no-tts"]

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = esc.main(["--simulate-hull",
                               "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2", *common])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("hull simulation", out)
            self.assertIn("baseline (armed: 90, 80, 70, 60, 50, 40, 30, 20, 10)", out)
            for pct in (90, 80, 70, 60, 50, 40, 30, 20, 10):
                self.assertIn(f'SPEAK: "Hull is at {pct} percent"', out)
            self.assertNotIn("Shields", out)

            # hull burst: only the lowest crossed hull threshold is announced
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = esc.main(["--simulate-hull", "100,49*2", *common])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn('SPEAK: "Hull is at 50 percent"', out)
            self.assertNotIn("Hull is at 60 percent", out)

            # hull alerts disabled in config: silent, baseline still works
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            raw["hull_thresholds"] = []
            cfg_path.write_text(json.dumps(raw), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = esc.main(["--simulate-hull", "100,40*2,4*2", *common])
            self.assertEqual(rc, 0)
            self.assertIn("hull callouts are disabled", buf.getvalue())
            self.assertNotIn("SPEAK:", buf.getvalue())

            err = io.StringIO()
            with redirect_stderr(err):
                rc = esc.main(["--simulate-hull", "120", *common])
            self.assertEqual(rc, 2)
            self.assertIn("Simulation error", err.getvalue())

            err = io.StringIO()
            with redirect_stderr(err):
                rc = esc.main(["--simulate", "100,74*2", "--simulate-hull", "100,74*2", *common])
            self.assertEqual(rc, 2)
            self.assertIn("not both", err.getvalue())

    def test_config_file_loading(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "custom.json"
            p.write_text(json.dumps({
                "thresholds": [80, 40], "confirm_samples": 1,
                "tts": {"enabled": False, "rate": 2},
            }), encoding="utf-8")
            args = esc.build_parser().parse_args(["--config", str(p)])
            cfg = esc.load_config(args)
            self.assertEqual(cfg.thresholds, (80.0, 40.0))
            self.assertEqual(cfg.confirm_samples, 1)
            self.assertFalse(cfg.tts_enabled)
            self.assertEqual(cfg.tts_rate, 2)
            self.assertEqual(cfg.tts_volume, 100)  # merged default preserved

    def test_version_and_sim_errors(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                esc.main(["--version"])
            self.assertEqual(ctx.exception.code, 0)
        version_out = buf.getvalue()
        self.assertIn(f"ED Shield Callout {esc.APP_VERSION}", version_out)
        self.assertIn("Copyright (C) 2026 Porkenbeans", version_out)
        self.assertIn("GPL-3.0-or-later", version_out)
        err = io.StringIO()
        with redirect_stderr(err):
            rc = esc.main(["--simulate", "200"])
        self.assertEqual(rc, 2)
        self.assertIn("Simulation error", err.getvalue())

    def test_notice_and_source_headers_carry_copyright(self) -> None:
        root = Path(__file__).resolve().parent
        notice = (root / "NOTICE").read_text(encoding="utf-8")
        self.assertIn("Copyright (C) 2026 Porkenbeans", notice)
        self.assertIn("GPLv3 section 7", notice)
        self.assertIn("ed_shield_callout.ico", notice)
        self.assertIn("license", notice.lower())
        for rel in ("ed_shield_callout.py", "test_ed_shield_callout.py",
                    "tts/kokoro_worker.py", "tts/piper_worker.py",
                    "launcher/EDShieldCalloutLauncher.cs",
                    "create_desktop_shortcut.ps1", "run_shield_callout.bat",
                    "choose_voice.bat", "run_tests.bat", "launcher/build_launcher.bat"):
            head = (root / rel).read_text(encoding="utf-8", errors="replace")[:600]
            self.assertIn("Copyright (C) 2026 Porkenbeans", head, rel)
            self.assertIn("GPL-3.0-or-later", head, rel)
            self.assertIn("NOTICE", head, rel)

    def test_voice_cli_override_does_not_touch_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "custom.json"
            p.write_text(json.dumps({"thresholds": [80, 40], "tts": {"voice": "af_bella"}}),
                         encoding="utf-8")
            before = p.read_bytes()
            cfg = esc.load_config(esc.build_parser().parse_args(["--config", str(p), "--voice", "emma"]))
            self.assertEqual(cfg.tts_voice, "bf_emma")
            self.assertEqual(cfg.tts_engine, "kokoro")
            self.assertEqual(cfg.thresholds, (80.0, 40.0))
            cfg = esc.load_config(esc.build_parser().parse_args(
                ["--config", str(p), "--voice", "en_US-ljspeech-high"]))
            self.assertEqual((cfg.tts_voice, cfg.tts_engine), ("en_US-ljspeech-high", "piper"))
            self.assertEqual(p.read_bytes(), before)  # --voice is a one-run override only
            with self.assertRaises(esc.ConfigError):
                esc.load_config(esc.build_parser().parse_args(["--config", str(p), "--voice", "nobody"]))

    def test_save_voice_to_config_preserves_other_content(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "config.json"
            text = (
                '{\n'
                '  "thresholds": [90, 50],\n'
                '  "phrases": {"50": "Half shields!"},\n'
                '  "custom_note": "keep me",\n'
                '  "tts": {\n'
                '    "enabled": true,\n'
                '    "engine": "kokoro",\n'
                '    "voice": "af_bella",\n'
                '    "rate": 3\n'
                '  }\n'
                '}\n'
            )
            p.write_text(text, encoding="utf-8")
            esc.save_voice_to_config(p, "bf_emma", "kokoro")
            new_text = p.read_text(encoding="utf-8")
            data = json.loads(new_text)
            self.assertEqual(data["tts"]["voice"], "bf_emma")
            self.assertEqual(data["tts"]["engine"], "kokoro")
            self.assertEqual(data["tts"]["rate"], 3)
            self.assertEqual(data["tts"]["enabled"], True)
            self.assertEqual(data["thresholds"], [90, 50])
            self.assertEqual(data["custom_note"], "keep me")
            self.assertIn('"phrases": {"50": "Half shields!"}', new_text)
            self.assertIn('"voice": "bf_emma"', new_text)
            self.assertFalse((Path(td) / "config.json.tmp").exists())

    def test_save_voice_to_config_creates_default_and_rejects_bad_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fresh = Path(td) / "new" / "config.json"
            esc.save_voice_to_config(fresh, "af_heart", "kokoro")
            data = json.loads(fresh.read_text(encoding="utf-8"))
            self.assertEqual((data["tts"]["engine"], data["tts"]["voice"]), ("kokoro", "af_heart"))
            self.assertIn("90", data["phrases"])
            self.assertIn("10", data["phrases"])
            self.assertEqual(data["phrases"]["90"], "Shields are at 90 percent")
            cfg = esc.validate_config(data)
            self.assertEqual(cfg.tts_voice, "af_heart")
            self.assertEqual(cfg.tts_rate, 0)
            bad = Path(td) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(esc.ConfigError):
                esc.save_voice_to_config(bad, "bf_emma", "kokoro")
            self.assertEqual(bad.read_text(encoding="utf-8"), "{not json")
            with self.assertRaises(esc.ConfigError):
                esc.save_voice_to_config(bad, "bf_emma", "nope")


class TtsEngineTests(unittest.TestCase):
    def test_default_engine_is_open_source_kokoro_bella(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.tts_engine, "kokoro")
        self.assertEqual(cfg.tts_voice, "af_bella")
        self.assertEqual(cfg.tts_dir, Path("tts"))
        tts = esc.make_tts(cfg)
        self.assertIsInstance(tts, esc.KokoroTts)
        self.assertEqual(tts.model_path.name, "kokoro-v1.0.onnx")
        self.assertEqual(tts.model_path.parent.name, "kokoro")
        self.assertEqual(tts.voices_path.name, "voices-v1.0.bin")
        self.assertEqual(tts.pylibs_dir.name, "pylibs")
        self.assertEqual(tts.worker_script.name, "kokoro_worker.py")
        self.assertEqual(tts.voice, "af_bella")
        self.assertEqual(tts.lang, "en-us")
        self.assertEqual(tts.speed, 1.0)
        self.assertIn("Kokoro", esc.tts_engine_label(cfg))
        self.assertIn("af_bella", esc.tts_engine_label(cfg))

    def test_kokoro_rate_and_lang_mapping(self) -> None:
        self.assertEqual(esc.kokoro_rate_to_speed(0), 1.0)
        self.assertGreater(esc.kokoro_rate_to_speed(4), 1.0)
        self.assertLess(esc.kokoro_rate_to_speed(-4), 1.0)
        self.assertEqual(esc.kokoro_rate_to_speed(50), 1.6)   # clamped
        self.assertEqual(esc.kokoro_rate_to_speed(-50), 0.6)  # clamped
        self.assertEqual(esc.kokoro_lang_for_voice("af_bella"), "en-us")
        self.assertEqual(esc.kokoro_lang_for_voice("bf_emma"), "en-gb")
        self.assertEqual(esc.kokoro_lang_for_voice(""), "en-us")

    def test_kokoro_heading_in_voice_list_and_assets(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        tts_dir = esc.tts_dir_for_config(cfg)
        voices = esc.list_kokoro_voices(tts_dir)
        self.assertIn("af_bella", voices)
        self.assertIn("af_heart", voices)
        self.assertGreaterEqual(len(voices), 50)
        self.assertEqual(esc.list_kokoro_voices(Path("no_such_dir")), [])

    def test_missing_kokoro_assets_fail_cleanly(self) -> None:
        logs: list[str] = []
        tts = esc.KokoroTts(
            model_path=Path("no_such_dir") / "missing.onnx",
            voices_path=Path("no_such_dir") / "missing.bin",
            pylibs_dir=Path("no_such_dir") / "pylibs",
            worker_script=Path("no_such_dir") / "kokoro_worker.py",
            log=logs.append,
        )
        self.assertFalse(tts.prewarm())
        self.assertFalse(tts.speak_sync("Shields 75 percent."))
        self.assertTrue(any("not found" in m for m in logs), logs)
        self.assertTrue(all(m.startswith("Kokoro TTS:") for m in logs), logs)
        tts.close(drain=False)

    def test_piper_engine_is_opt_in(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["tts"]["engine"] = "piper"
        raw["tts"]["voice"] = "en_US-ljspeech-high"
        cfg = esc.validate_config(raw)
        tts = esc.make_tts(cfg)
        self.assertIsInstance(tts, esc.PiperTts)
        self.assertNotIsInstance(tts, esc.KokoroTts)
        self.assertEqual(tts.model_path.name, "en_US-ljspeech-high.onnx")
        self.assertEqual(tts.worker_script.name, "piper_worker.py")

    def test_piper_rate_maps_to_length_scale(self) -> None:
        self.assertEqual(esc.piper_rate_to_length_scale(0), 1.0)
        self.assertLess(esc.piper_rate_to_length_scale(4), 1.0)
        self.assertGreater(esc.piper_rate_to_length_scale(-4), 1.0)
        self.assertEqual(esc.piper_rate_to_length_scale(50), 0.5)   # clamped
        self.assertEqual(esc.piper_rate_to_length_scale(-50), 1.5)  # clamped

    def test_invalid_tts_engine_rejected(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["tts"]["engine"] = "espeak"
        with self.assertRaises(esc.ConfigError):
            esc.validate_config(raw)
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["tts"]["voice"] = "  "
        with self.assertRaises(esc.ConfigError):
            esc.validate_config(raw)
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["tts"]["dir"] = ""
        with self.assertRaises(esc.ConfigError):
            esc.validate_config(raw)

    def test_sapi_engine_is_opt_in(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["tts"]["engine"] = "sapi"
        raw["tts"]["voice"] = ""
        cfg = esc.validate_config(raw)
        self.assertIsInstance(esc.make_tts(cfg), esc.SapiTts)

    def test_missing_piper_assets_fail_cleanly(self) -> None:
        logs: list[str] = []
        tts = esc.PiperTts(
            model_path=Path("no_such_dir") / "missing.onnx",
            pylibs_dir=Path("no_such_dir") / "pylibs",
            worker_script=Path("no_such_dir") / "piper_worker.py",
            log=logs.append,
        )
        self.assertFalse(tts.prewarm())
        self.assertFalse(tts.speak_sync("Shields 75 percent."))
        self.assertTrue(any("not found" in m for m in logs), logs)
        tts.close(drain=False)

    def test_list_piper_voices_scans_installed_folder(self) -> None:
        tts_dir = esc.tts_dir_for_config(esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG))))
        self.assertTrue(tts_dir.is_dir(), tts_dir)
        self.assertIn("en_US-ljspeech-high", esc.list_piper_voices(tts_dir))
        self.assertEqual(esc.list_piper_voices(Path("no_such_dir")), [])

    def test_tts_startup_problem_detects_missing_bundled_files(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        self.assertIsNone(esc.tts_startup_problem(cfg))  # the real project folder has its assets
        with tempfile.TemporaryDirectory() as td:
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            raw["tts"]["dir"] = str(Path(td) / "tts")  # source-only checkout: no models, no pylibs
            kokoro_cfg = esc.validate_config(raw)
            problem = esc.tts_startup_problem(kokoro_cfg)
            self.assertIsNotNone(problem)
            self.assertIn("Kokoro model not found", problem)
            raw["tts"]["engine"] = "piper"
            raw["tts"]["voice"] = "en_US-ljspeech-high"
            piper_problem = esc.tts_startup_problem(esc.validate_config(raw))
            self.assertIsNotNone(piper_problem)
            self.assertIn("Piper voice model not found", piper_problem)
            raw["tts"]["engine"] = "sapi"
            raw["tts"]["voice"] = ""
            self.assertIsNone(esc.tts_startup_problem(esc.validate_config(raw)))

    def test_tts_startup_help_points_to_release_download(self) -> None:
        text = esc._tts_startup_help("Kokoro model not found: X")
        self.assertIn("Kokoro model not found: X", text)
        self.assertIn("ed-shield-callout-main", text)
        self.assertIn("Code -> Download ZIP", text)
        self.assertIn(f"{esc.APP_URL}/releases/latest", text)
        self.assertIn("ED-Shield-Callout.exe", text)
        self.assertIn("Releases page", text)

    def test_kokoro_worker_accepts_per_request_voice(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        tts = esc.make_tts(cfg)
        payload = json.loads(tts._request_payload(7, "Shields 75 percent.", Path("out.wav")))
        self.assertEqual(payload, {"id": 7, "text": "Shields 75 percent.", "out": "out.wav",
                                   "voice": "af_bella", "lang": "en-us"})
        tts.set_voice("bf_emma")
        self.assertEqual((tts.voice, tts.lang), ("bf_emma", "en-gb"))
        payload = json.loads(tts._request_payload(8, "Shields 50 percent.", Path("out.wav")))
        self.assertEqual((payload["voice"], payload["lang"]), ("bf_emma", "en-gb"))
        tts.set_voice("ff_siwis")
        self.assertEqual((tts.voice, tts.lang), ("ff_siwis", "fr-fr"))
        tts.set_voice("")
        self.assertEqual((tts.voice, tts.lang), ("af_bella", "en-us"))
        worker = (Path(__file__).resolve().parent / "tts" / "kokoro_worker.py").read_text(encoding="utf-8")
        self.assertIn('req.get("voice")', worker)
        self.assertIn('req.get("lang")', worker)
        self.assertIn("get_voice_style", worker)

    def test_kokoro_voice_catalog_groups_and_samples(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        kokoro = esc.list_kokoro_voices(esc.tts_dir_for_config(cfg))
        groups = esc._voice_picker_groups(cfg)
        self.assertGreaterEqual(len(groups), 9)
        self.assertEqual(groups[0]["engine"], "kokoro")
        self.assertEqual(groups[0]["label"], "American English female")
        self.assertIn("af_bella", groups[0]["voices"])
        self.assertIn("af_heart", groups[0]["voices"])
        self.assertEqual(groups[-1]["engine"], "piper")
        self.assertIn("en_US-ljspeech-high", groups[-1]["voices"])
        kokoro_total = sum(len(g["voices"]) for g in groups if g["engine"] == "kokoro")
        self.assertEqual(kokoro_total, len(kokoro))
        for value in esc.KOKORO_VOICE_GROUPS.values():
            self.assertIn(value[2], esc.VOICE_PICKER_SAMPLES, value)
            self.assertTrue(esc.VOICE_PICKER_SAMPLES[value[2]].strip())
        self.assertIn("Escudos", esc.voice_picker_sample("ef_dora"))
        self.assertIn("Boucliers", esc.voice_picker_sample("ff_siwis"))
        self.assertIn("シールド", esc.voice_picker_sample("jf_alpha"))
        self.assertEqual(esc.voice_picker_sample("af_bella"), esc.VOICE_PICKER_SAMPLE)
        self.assertEqual(esc.voice_picker_sample("en_US-ljspeech-high"), esc.VOICE_PICKER_SAMPLE)
        self.assertEqual(esc.kokoro_lang_for_voice("zf_xiaobei"), "cmn")
        self.assertEqual(esc.kokoro_voice_label("bf_emma"), "Emma (British English female)")
        self.assertEqual(esc.kokoro_voice_nick("af_heart"), "Heart")

    def test_resolve_voice_query(self) -> None:
        voices = ["af_bella", "af_heart", "bf_emma", "bf_bella"]
        self.assertEqual(esc.resolve_voice_query("af_bella", voices), "af_bella")
        self.assertEqual(esc.resolve_voice_query("  HEART ", voices), "af_heart")
        self.assertEqual(esc.resolve_voice_query("emma", voices), "bf_emma")
        with self.assertRaises(ValueError) as ctx:
            esc.resolve_voice_query("bella", voices)
        self.assertIn("ambiguous", str(ctx.exception))
        self.assertIn("af_bella", str(ctx.exception))
        self.assertIn("bf_bella", str(ctx.exception))
        with self.assertRaises(ValueError):
            esc.resolve_voice_query("nobody", voices)
        with self.assertRaises(ValueError):
            esc.resolve_voice_query("", voices)


class VoicePickerTests(unittest.TestCase):
    class _FakeTts:
        def __init__(self, engine: str, voice: str, log: list[tuple[str, str]]):
            self.engine = engine
            self.voice = voice
            self.log = log

        def prewarm(self) -> bool:
            self.log.append((self.engine, "prewarm"))
            return True

        def set_voice(self, voice: str) -> None:
            self.voice = voice
            self.log.append((self.engine, f"set:{voice}"))

        def speak_sync(self, text: str) -> bool:
            self.log.append((self.engine, f"speak:{self.voice}:{text[:12]}"))
            return True

        def close(self, drain: bool = True, timeout: float = 0.0) -> None:
            self.log.append((self.engine, "close"))

    def _run(self, inputs: list[str], config_text: str | None = None) -> tuple[int, str, list[tuple[str, str]], Path, tempfile.TemporaryDirectory]:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        cfg_path = Path(td.name) / "config.json"
        cfg_path.write_text(config_text if config_text is not None else json.dumps(esc.DEFAULT_CONFIG),
                            encoding="utf-8")
        args = esc.build_parser().parse_args(["--config", str(cfg_path)])
        cfg = esc.load_config(args)
        answers = list(inputs)
        out: list[str] = []
        log: list[tuple[str, str]] = []

        def fake_input(_prompt: str) -> str:
            if not answers:
                raise EOFError
            return answers.pop(0)

        rc = esc.run_pick_voice(cfg, args, input_fn=fake_input, out_fn=out.append,
                                tts_factory=lambda engine, voice: self._FakeTts(engine, voice, log))
        return rc, "\n".join(out), log, cfg_path, td

    def test_scripted_picker_auditions_then_saves_choice(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        groups = esc._voice_picker_groups(cfg)
        bf_index = next(i for i, g in enumerate(groups, 1)
                        if g["engine"] == "kokoro" and g["label"] == "British English female")
        bf_voices = groups[bf_index - 1]["voices"]
        # group -> voice 1 -> next voice -> save (Enter)
        rc, out, log, cfg_path, _td = self._run(
            [str(bf_index), "1", "n", ""],
            json.dumps({"thresholds": [80, 40], "tts": {"voice": "af_bella"}}),
        )
        self.assertEqual(rc, 0, out)
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(data["tts"]["engine"], "kokoro")
        self.assertEqual(data["tts"]["voice"], bf_voices[1])
        self.assertEqual(data["thresholds"], [80, 40])
        self.assertIn(f"Saved: engine=kokoro, voice={bf_voices[1]}", out)
        self.assertIn(f"Playing {bf_voices[0]}", out)
        self.assertIn(f"Playing {bf_voices[1]}", out)
        self.assertIn(("kokoro", f"set:{bf_voices[1]}"), log)
        self.assertTrue(any(e == "kokoro" and v.startswith(f"speak:{bf_voices[1]}:") for e, v in log))
        self.assertEqual(log.count(("kokoro", "close")), 1)

    def test_scripted_picker_quit_keeps_config(self) -> None:
        original = json.dumps({"tts": {"voice": "af_bella"}})
        rc, out, log, cfg_path, _td = self._run(["q"], original)
        self.assertEqual(rc, 0)
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), original)
        self.assertEqual(log, [])
        rc, out, _log, cfg_path, _td = self._run(["1", "definitely-not-a-voice", "q"], original)
        self.assertEqual(rc, 0)
        self.assertIn("unknown voice 'definitely-not-a-voice'", out)
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), original)

    def test_scripted_picker_other_language_uses_localized_sample(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        groups = esc._voice_picker_groups(cfg)
        es_index = next(i for i, g in enumerate(groups, 1)
                        if g["engine"] == "kokoro" and g["label"] == "Spanish female")
        rc, out, log, cfg_path, _td = self._run([str(es_index), "1", ""])
        self.assertEqual(rc, 0, out)
        self.assertIn("Escudos al 90 por ciento", out)
        first = groups[es_index - 1]["voices"][0]
        self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["tts"]["voice"], first)
        self.assertTrue(any(v.startswith(f"speak:{first}:Escudos al 9") for e, v in log if e == "kokoro"))

    def test_scripted_picker_accepts_nickname_and_preview_saves_current(self) -> None:
        original = json.dumps({"tts": {"voice": "af_bella", "engine": "kokoro"}})
        rc, out, log, cfg_path, _td = self._run(["emma", "", ], original)
        self.assertEqual(rc, 0, out)
        self.assertIn("Playing bf_emma", out)
        self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["tts"]["voice"], "bf_emma")
        rc, out, log, cfg_path, _td = self._run(["p", ""], original)
        self.assertEqual(rc, 0, out)
        self.assertIn("Playing af_bella", out)
        self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["tts"]["voice"], "af_bella")


class TtsQueueCacheTests(unittest.TestCase):
    class _QueueFake(esc.PiperTts):
        def __init__(self, tmpdir: str, **kw):
            super().__init__(model_path=Path(tmpdir) / "fake.onnx",
                             pylibs_dir=Path(tmpdir),
                             worker_script=Path(tmpdir) / "worker.py",
                             log=lambda _m: None,
                             cache_dir=Path(tmpdir) / "cache", **kw)
            self.spoken: list[str] = []
            self.rendered: list[str] = []
            self.delay = float(kw.pop("delay", 0.05)) if "delay" in kw else 0.05

        def _speak_sync(self, text: str, *, turn=None) -> bool:
            self.spoken.append(text)
            time.sleep(self.delay)
            return True

        def _prerender_one(self, text: str) -> None:
            self.rendered.append(text)
            time.sleep(self.delay)

    @staticmethod
    def _wait_for(predicate, timeout: float = 2.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return True
            time.sleep(0.005)
        return predicate()

    def _fake(self, tmpdir: str, **kw) -> "TtsQueueCacheTests._QueueFake":
        delay = kw.pop("delay", 0.12)
        tts = TtsQueueCacheTests._QueueFake(tmpdir, **kw)
        tts.delay = delay
        return tts

    def test_drop_stale_keeps_only_latest_queued(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = self._fake(td)
            try:
                tts.speak("one")
                self.assertTrue(self._wait_for(lambda: tts.spoken == ["one"]))
                tts.speak("two")
                tts.speak("three")
                self.assertTrue(tts.wait_drained(timeout=2.0))
                self.assertEqual(tts.spoken, ["one", "three"])
            finally:
                tts.close(drain=False)

    def test_fifo_when_drop_stale_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = self._fake(td, drop_stale=False, delay=0.01)
            try:
                for text in ("a", "b", "c"):
                    tts.speak(text)
                self.assertTrue(tts.wait_drained(timeout=3.0))
                self.assertEqual(tts.spoken, ["a", "b", "c"])
            finally:
                tts.close(drain=False)

    def test_prerender_yields_to_live_speech(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = self._fake(td, delay=0.08)
            try:
                tts.prerender(["p1", "p2", "p3"])
                self.assertTrue(self._wait_for(lambda: len(tts.rendered) >= 1))
                tts.speak("live")
                self.assertTrue(tts.wait_drained(timeout=3.0))
                self.assertEqual(tts.spoken, ["live"])
                self.assertTrue(self._wait_for(lambda: len(tts.rendered) == 3))
                self.assertEqual(tts.rendered, ["p1", "p2", "p3"])
            finally:
                tts.close(drain=False)

    class _CacheFake(esc.PiperTts):
        def __init__(self, tmpdir: str):
            super().__init__(model_path=Path(tmpdir) / "fake.onnx",
                             pylibs_dir=Path(tmpdir),
                             worker_script=Path(tmpdir) / "worker.py",
                             log=lambda _m: None,
                             cache_dir=Path(tmpdir) / "cache")
            self.synth_calls: list[str] = []
            self.played: list[Path] = []

        def _synthesize(self, text: str, out_path: Path) -> bool:
            self.synth_calls.append(text)
            out_path.write_bytes(b"RIFF" + b"\x00" * 100)
            return True

        def _play(self, wav_path: Path) -> bool:
            self.played.append(Path(wav_path))
            return True

    def test_cache_reuses_synthesized_wav(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = TtsQueueCacheTests._CacheFake(td)
            self.assertTrue(tts.speak_sync("Shields 75 percent"))
            self.assertTrue(tts.speak_sync("Shields 75 percent"))
            self.assertEqual(tts.synth_calls, ["Shields 75 percent"])
            self.assertEqual(len(tts.played), 2)
            self.assertEqual(tts.played[0], tts.played[1])
            self.assertEqual(tts.played[0], tts.cache_path_for("Shields 75 percent"))
            self.assertIsNotNone(tts.cached_path("Shields 75 percent"))
            # a new phrase is synthesized once, then served from cache
            tts._prerender_one("Shields 50 percent")
            self.assertTrue(tts.speak_sync("Shields 50 percent"))
            self.assertEqual(tts.synth_calls, ["Shields 75 percent", "Shields 50 percent"])
            self.assertIsNotNone(tts.cached_path("Shields 50 percent"))
            tts.close(drain=False)

    def test_cache_key_varies_with_voice_and_speed(self) -> None:
        common = dict(model_path=Path("k.onnx"), voices_path=Path("v.bin"),
                      pylibs_dir=Path("."), worker_script=Path("w.py"))
        bella = esc.KokoroTts(voice="af_bella", rate=0, **common)
        heart = esc.KokoroTts(voice="af_heart", rate=0, **common)
        fast = esc.KokoroTts(voice="af_bella", rate=4, **common)
        keys = {bella.cache_key("Shields 75 percent"),
                heart.cache_key("Shields 75 percent"),
                fast.cache_key("Shields 75 percent")}
        self.assertEqual(len(keys), 3)


class HudTests(unittest.TestCase):
    def test_hud_config_defaults(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        self.assertTrue(cfg.hud_enabled)
        self.assertEqual(cfg.hud_position, "anchor")
        self.assertEqual(cfg.hud_x, 0)
        self.assertEqual(cfg.hud_y, 0)
        self.assertEqual(cfg.hud_anchor, "bottom-left")
        self.assertEqual(cfg.hud_margin_x, 118)
        self.assertEqual(cfg.hud_margin_y, 300)
        self.assertEqual(cfg.hud_scale, 1.0)
        self.assertEqual(cfg.hud_opacity, 0.95)
        self.assertTrue(cfg.hud_show_hull)
        self.assertEqual(cfg.hud_toast_seconds, 2.5)
        self.assertTrue(cfg.hud_hide_when_unfocused)

    def test_hud_config_overrides(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["hud"].update({"anchor": "top-right", "margin_x": 40, "margin_y": 24,
                           "scale": 1.5, "opacity": 0.6, "show_hull": False,
                           "toast_seconds": 4.0, "hide_when_unfocused": True})
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.hud_position, "anchor")
        self.assertEqual(cfg.hud_anchor, "top-right")
        self.assertEqual(cfg.hud_margin_x, 40)
        self.assertEqual(cfg.hud_margin_y, 24)
        raw["hud"].update({"position": "free", "x": 500, "y": -40})
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.hud_position, "free")
        self.assertEqual(cfg.hud_x, 500)
        self.assertEqual(cfg.hud_y, -40)
        # older configs without position/x/y merge onto the anchored defaults
        del raw["hud"]["position"], raw["hud"]["x"], raw["hud"]["y"]
        merged = esc._deep_merge(json.loads(json.dumps(esc.DEFAULT_CONFIG)), raw)
        cfg = esc.validate_config(merged)
        self.assertEqual((cfg.hud_position, cfg.hud_x, cfg.hud_y), ("anchor", 0, 0))
        self.assertEqual(cfg.hud_scale, 1.5)
        self.assertEqual(cfg.hud_opacity, 0.6)
        self.assertFalse(cfg.hud_show_hull)
        self.assertEqual(cfg.hud_toast_seconds, 4.0)
        self.assertTrue(cfg.hud_hide_when_unfocused)

    def test_invalid_hud_configs_rejected(self) -> None:
        for mutate in (
            lambda h: h.__setitem__("anchor", "middle"),
            lambda h: h.__setitem__("margin_x", -1),
            lambda h: h.__setitem__("margin_y", 99999),
            lambda h: h.__setitem__("scale", 0.1),
            lambda h: h.__setitem__("opacity", 2.0),
            lambda h: h.__setitem__("show_hull", "yes"),
            lambda h: h.__setitem__("toast_seconds", 0.1),
            lambda h: h.__setitem__("enabled", "yes"),
            lambda h: h.__setitem__("hide_when_unfocused", 1),
            lambda h: h.__setitem__("position", "middle"),
            lambda h: h.__setitem__("position", 1),
            lambda h: h.__setitem__("x", "10"),
            lambda h: h.__setitem__("x", 1.5),
            lambda h: h.__setitem__("x", 30000),
            lambda h: h.__setitem__("y", True),
            lambda h: h.__setitem__("y", -30000),
        ):
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            mutate(raw["hud"])
            with self.assertRaises(esc.ConfigError):
                esc.validate_config(raw)
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["hud"] = "on"
        with self.assertRaises(esc.ConfigError):
            esc.validate_config(raw)

    def test_hud_cli_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hud.json"
            raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
            raw["hud"]["enabled"] = False
            p.write_text(json.dumps(raw), encoding="utf-8")
            args = esc.build_parser().parse_args(["--config", str(p)])
            self.assertFalse(esc.load_config(args).hud_enabled)
            args = esc.build_parser().parse_args(["--config", str(p), "--hud"])
            self.assertTrue(esc.load_config(args).hud_enabled)
            args = esc.build_parser().parse_args(["--config", str(p), "--hud-preview"])
            self.assertTrue(esc.load_config(args).hud_enabled)
            args = esc.build_parser().parse_args(["--config", str(p), "--move-hud"])
            self.assertTrue(esc.load_config(args).hud_enabled)
            raw["hud"]["enabled"] = True
            p.write_text(json.dumps(raw), encoding="utf-8")
            args = esc.build_parser().parse_args(["--config", str(p), "--no-hud"])
            self.assertFalse(esc.load_config(args).hud_enabled)
            self.assertTrue(esc.build_parser().parse_args(["--move-hud"]).move_hud)
            self.assertFalse(esc.build_parser().parse_args([]).move_hud)

    def test_hud_position_helpers(self) -> None:
        w, h = esc.HUD_W, esc.HUD_TOAST_H + esc.HUD_GAP + esc.HUD_PANEL_H_HULL
        self.assertEqual(esc.anchor_hud_position("bottom-left", 118, 300, w, h, 1920, 1080),
                         (118, 1080 - 300 - h))
        self.assertEqual(esc.anchor_hud_position("top-left", 118, 300, w, h, 1920, 1080), (118, 300))
        self.assertEqual(esc.anchor_hud_position("top-right", 118, 300, w, h, 1920, 1080),
                         (1920 - 118 - w, 300))
        self.assertEqual(esc.anchor_hud_position("bottom-right", 118, 300, w, h, 1920, 1080),
                         (1920 - 118 - w, 1080 - 300 - h))
        self.assertEqual(esc.anchor_hud_position("bottom-left", 5000, 5000, w, h, 1920, 1080),
                         (1920 - w, 0))
        # free position: kept inside a single screen ...
        self.assertEqual(esc.clamp_hud_position(500, 400, w, h, 0, 0, 1920, 1080), (500, 400))
        self.assertEqual(esc.clamp_hud_position(-50, 200, w, h, 0, 0, 1920, 1080), (0, 200))
        self.assertEqual(esc.clamp_hud_position(5000, 5000, w, h, 0, 0, 1920, 1080),
                         (1920 - w, 1080 - h))
        # ... and may use monitors left of / above the primary (negative origin)
        self.assertEqual(esc.clamp_hud_position(-2000, 500, w, h, -1920, -200, 3840, 1280),
                         (-1920, 500))
        self.assertEqual(esc.clamp_hud_position(-100, 500, w, h, -1920, -200, 3840, 1280),
                         (-100, 500))
        self.assertEqual(esc.clamp_hud_position(9000, 9000, w, h, -1920, -200, 3840, 1280),
                         (-1920 + 3840 - w, -200 + 1280 - h))

    def test_save_hud_position_to_config_preserves_other_content(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "config.json"
            text = (
                '{\n'
                '  "thresholds": [90, 50],\n'
                '  "phrases": {"50": "Half shields!"},\n'
                '  "custom_note": "keep me",\n'
                '  "hud": {\n'
                '    "enabled": true,\n'
                '    "position": "anchor",\n'
                '    "x": 0,\n'
                '    "y": 0,\n'
                '    "anchor": "top-right",\n'
                '    "margin_x": 40\n'
                '  }\n'
                '}\n'
            )
            p.write_text(text, encoding="utf-8")
            esc.save_hud_position_to_config(p, position="free", x=321, y=654)
            new_text = p.read_text(encoding="utf-8")
            data = json.loads(new_text)
            self.assertEqual((data["hud"]["position"], data["hud"]["x"], data["hud"]["y"]),
                             ("free", 321, 654))
            self.assertEqual(data["hud"]["anchor"], "top-right")
            self.assertEqual(data["hud"]["margin_x"], 40)
            self.assertEqual(data["thresholds"], [90, 50])
            self.assertEqual(data["custom_note"], "keep me")
            self.assertIn('"phrases": {"50": "Half shields!"}', new_text)
            self.assertIn('"custom_note": "keep me"', new_text)
            self.assertIn('"anchor": "top-right"', new_text)
            self.assertFalse((Path(td) / "config.json.tmp").exists())
            esc.save_hud_position_to_config(p, position="anchor")
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual((data["hud"]["position"], data["hud"]["x"], data["hud"]["y"]),
                             ("anchor", 0, 0))
            self.assertEqual(data["hud"]["anchor"], "top-right")

    def test_save_hud_position_adds_keys_to_old_configs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "old.json"
            p.write_text('{\n  "hud": {\n    "anchor": "top-left"\n  },\n  "custom": 1\n}\n',
                         encoding="utf-8")
            esc.save_hud_position_to_config(p, position="free", x=-12, y=34)
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(data["hud"]["anchor"], "top-left")
            self.assertEqual((data["hud"]["position"], data["hud"]["x"], data["hud"]["y"]),
                             ("free", -12, 34))
            self.assertEqual(data["custom"], 1)
            merged = esc._deep_merge(json.loads(json.dumps(esc.DEFAULT_CONFIG)), data)
            cfg = esc.validate_config(merged)
            self.assertEqual((cfg.hud_position, cfg.hud_x, cfg.hud_y), ("free", -12, 34))

    def test_save_hud_position_creates_default_and_rejects_bad_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fresh = Path(td) / "new" / "config.json"
            esc.save_hud_position_to_config(fresh, position="free", x=700, y=90)
            data = json.loads(fresh.read_text(encoding="utf-8"))
            self.assertEqual((data["hud"]["position"], data["hud"]["x"], data["hud"]["y"]),
                             ("free", 700, 90))
            self.assertEqual(data["hud"]["anchor"], "bottom-left")
            cfg = esc.validate_config(data)
            self.assertEqual((cfg.hud_position, cfg.hud_x, cfg.hud_y), ("free", 700, 90))
            bad = Path(td) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(esc.ConfigError):
                esc.save_hud_position_to_config(bad, position="free", x=1, y=2)
            self.assertEqual(bad.read_text(encoding="utf-8"), "{not json")
            with self.assertRaises(esc.ConfigError):
                esc.save_hud_position_to_config(bad, position="middle", x=1, y=2)
            ok = Path(td) / "ok.json"
            ok.write_text(json.dumps(esc.DEFAULT_CONFIG), encoding="utf-8")
            with self.assertRaises(esc.ConfigError):
                esc.save_hud_position_to_config(ok, position="free", x=1, y="2")  # type: ignore[arg-type]
            with self.assertRaises(esc.ConfigError):
                esc.save_hud_position_to_config(ok, position="free", x=30000, y=2)
            self.assertEqual(json.loads(ok.read_text(encoding="utf-8"))["hud"]["position"], "anchor")

    def test_hud_move_mode_api(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        hud = esc.HudOverlay(cfg)
        self.assertFalse(hud.is_moving())
        hud.toggle_move()
        self.assertTrue(hud._want_move)
        hud.toggle_move()
        self.assertFalse(hud._want_move)
        hud.begin_move()
        self.assertTrue(hud._want_move)
        hud.reset_position()
        self.assertFalse(hud._want_move)
        self.assertTrue(hud._want_reset)
        self.assertFalse(hud.move_finished.is_set())
        self.assertEqual(hud.error, "")
        moved = []
        hud2 = esc.HudOverlay(cfg, on_moved=lambda x, y: moved.append((x, y)))
        hud2._move_dirty = False
        hud2._commit_position()
        self.assertEqual(moved, [])
        hud2._x, hud2._y = 321, 123
        hud2._move_dirty = True
        hud2._commit_position()
        self.assertEqual(moved, [(321, 123)])
        self.assertEqual((hud2._position, hud2._free_x, hud2._free_y), ("free", 321, 123))

    def test_phrase_threshold(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        state = esc.make_state(cfg)
        self.assertEqual(esc._phrase_threshold(
            state, "Shields are at 90 percent", False), 90.0)
        self.assertEqual(esc._phrase_threshold(state, "Shields are at 10 percent", False), 10.0)
        self.assertEqual(esc._phrase_threshold(state, "Shields restored to 50 percent.", True), 50.0)
        self.assertEqual(esc._phrase_threshold(state, "Shields fully restored.", True), 100.0)
        self.assertIsNone(esc._phrase_threshold(state, "nope", False))

    @unittest.skipUnless(esc._PIL_AVAILABLE, "Pillow not installed")
    def test_render_hud_frames(self) -> None:
        now = 1000.0
        ticks = (75.0, 50.0, 25.0, 10.0)
        searching = esc.render_hud(esc.HudSnapshot(ticks=ticks), now,
                                   show_hull=True, toast_seconds=2.5)
        self.assertEqual(searching.size, (esc.HUD_W, esc.HUD_TOAST_H + esc.HUD_GAP + esc.HUD_PANEL_H_HULL))
        self.assertEqual(searching.mode, "RGBA")
        self.assertEqual(searching.getpixel((5, 5))[3], 0)       # no toast -> transparent top
        self.assertGreater(searching.getpixel((220, 150))[3], 100)  # panel body drawn

        live = esc.render_hud(esc.HudSnapshot(mode="live", ratio=0.634, hull_ratio=0.86,
                                              shield_max_mj=7195.0, armed_text="50, 25, 10-1",
                                              restore_text="25, 50, 75, 100", ticks=ticks),
                              now, show_hull=True, toast_seconds=2.5)
        self.assertEqual(live.size, searching.size)
        self.assertNotEqual(live.tobytes(), searching.tobytes())

        toast = esc.render_hud(esc.HudSnapshot(mode="live", ratio=0.238, hull_ratio=0.86,
                                               shield_max_mj=7195.0, warning=True,
                                               toast_text="Warning, shields have dropped to 25 percent.",
                                               toast_kind="warning", toast_until=now + 2.0,
                                               hot_threshold=25.0, ticks=ticks),
                               now, show_hull=True, toast_seconds=2.5)
        self.assertGreater(toast.getpixel((220, 30))[3], 100)    # toast visible
        expired = esc.render_hud(esc.HudSnapshot(mode="live", ratio=0.238, hull_ratio=0.86,
                                                 shield_max_mj=7195.0, warning=True,
                                                 toast_text="Warning, shields have dropped to 25 percent.",
                                                 toast_kind="warning", toast_until=now - 0.1,
                                                 hot_threshold=25.0, ticks=ticks),
                                 now, show_hull=True, toast_seconds=2.5)
        self.assertEqual(expired.getpixel((5, 5))[3], 0)         # toast gone after expiry

        no_hull = esc.render_hud(esc.HudSnapshot(ticks=ticks), now, show_hull=False, toast_seconds=2.5)
        self.assertEqual(no_hull.size, (esc.HUD_W, esc.HUD_TOAST_H + esc.HUD_GAP + esc.HUD_PANEL_H_NO_HULL))

        scaled = esc.render_hud(esc.HudSnapshot(ticks=ticks), now, show_hull=True,
                                toast_seconds=2.5, scale=1.5)
        self.assertEqual(scaled.size, (int(round(esc.HUD_W * 1.5)),
                                       int(round(searching.size[1] * 1.5))))

    @unittest.skipUnless(esc._PIL_AVAILABLE, "Pillow not installed")
    def test_render_hud_move_hint(self) -> None:
        now = 1000.0
        snap = esc.HudSnapshot(mode="live", ratio=1.0, hull_ratio=0.86, shield_max_mj=7195.0,
                               armed_text="75, 50, 25, 10-1", restore_text="25, 50, 75, 100",
                               ticks=(75.0, 50.0, 25.0, 10.0))
        normal = esc.render_hud(snap, now, show_hull=True, toast_seconds=2.5)
        hint = esc.render_hud(snap, now, show_hull=True, toast_seconds=2.5, move_hint=True)
        self.assertEqual(hint.size, normal.size)
        self.assertNotEqual(hint.tobytes(), normal.tobytes())
        top_w = hint.size[0]
        self.assertTrue(any(hint.getpixel((x, 1))[3] > 0 for x in range(top_w)))    # dashed outline
        self.assertFalse(any(normal.getpixel((x, 1))[3] > 0 for x in range(top_w)))  # no toast -> transparent
        self.assertNotEqual(hint.crop((0, 264, top_w, hint.size[1])).tobytes(),
                            normal.crop((0, 264, top_w, normal.size[1])).tobytes())  # footer hint
        scaled = esc.render_hud(snap, now, show_hull=True, toast_seconds=2.5,
                                move_hint=True, scale=1.5)
        self.assertEqual(scaled.size, (int(round(esc.HUD_W * 1.5)),
                                       int(round(normal.size[1] * 1.5))))

    @unittest.skipUnless(esc._PIL_AVAILABLE, "Pillow not installed")
    def test_render_hud_hull_warning(self) -> None:
        now = 1000.0
        hull_ticks = (75.0, 50.0, 25.0, 10.0, 5.0)
        base = esc.HudSnapshot(mode="live", ratio=0.5, hull_ratio=0.24, shield_max_mj=7195.0,
                               ticks=(75.0, 50.0, 25.0, 10.0), hull_thresholds=hull_ticks)
        frame = esc.render_hud(base, now, show_hull=True, toast_seconds=2.5, opacity=1.0)
        self.assertEqual(frame.size, (esc.HUD_W, esc.HUD_TOAST_H + esc.HUD_GAP + esc.HUD_PANEL_H_HULL))
        py = esc.HUD_TOAST_H + esc.HUD_GAP
        hy = py + 172
        tx25 = 78 + 1 + int((372 - 78 - 2) * 0.25)
        self.assertEqual(frame.getpixel((88, hy + 4)), (255, 150, 60, 235))
        # non-hot hull tick only spans the 8 px bar; nothing red above it
        self.assertFalse(any(frame.getpixel((x, hy - 2))[:3] == esc.HUD_RED
                             for x in (tx25 - 1, tx25, tx25 + 1)))
        hot = esc.HudSnapshot(mode="live", ratio=0.5, hull_ratio=0.24, shield_max_mj=7195.0,
                              ticks=(75.0, 50.0, 25.0, 10.0), hull_thresholds=hull_ticks,
                              hull_hot=25.0)
        hot_frame = esc.render_hud(hot, now, show_hull=True, toast_seconds=2.5, opacity=1.0)
        self.assertNotEqual(hot_frame.tobytes(), frame.tobytes())
        # hot tick extends past the bar in HUD_RED and the bar fill turns red
        self.assertTrue(any(hot_frame.getpixel((x, hy - 2))[:3] == esc.HUD_RED
                            for x in (tx25 - 1, tx25, tx25 + 1)))
        self.assertEqual(hot_frame.getpixel((88, hy + 4)), (255, 90, 60, 235))

        hull_toast = esc.HudSnapshot(mode="live", ratio=0.5, hull_ratio=0.49, shield_max_mj=7195.0,
                                     toast_text="Hull 50 percent. Retreat recommended.",
                                     toast_kind="hull", toast_until=now + 2.0,
                                     ticks=(75.0, 50.0, 25.0, 10.0), hull_thresholds=hull_ticks)
        shield_toast = esc.replace(hull_toast, toast_text="Shields 50 percent",
                                   toast_kind="warning")
        hull_frame = esc.render_hud(hull_toast, now, show_hull=True, toast_seconds=2.5)
        shield_frame = esc.render_hud(shield_toast, now, show_hull=True, toast_seconds=2.5)
        self.assertGreater(hull_frame.getpixel((220, 30))[3], 100)   # toast visible
        self.assertNotEqual(hull_frame.crop((0, 0, esc.HUD_W, esc.HUD_TOAST_H)).tobytes(),
                            shield_frame.crop((0, 0, esc.HUD_W, esc.HUD_TOAST_H)).tobytes())
        # toast expiry removes the hull banner like any other toast
        expired = esc.replace(hull_toast, toast_until=now - 0.1)
        self.assertEqual(esc.render_hud(expired, now, show_hull=True,
                                        toast_seconds=2.5).getpixel((5, 5))[3], 0)

    def test_hud_overlay_hull_state(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        state = esc.make_state(cfg)
        state.baseline(1.0, hull_ratio=1.0)
        hud = esc.HudOverlay(cfg)
        snap = hud._snapshot()
        self.assertEqual(snap.hull_thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertIsNone(snap.hull_hot)
        sample = esc.ShieldSample(ratio=1.0, hull_ratio=0.49, shield_max_mj=7195.0,
                                  hull_max=1000.0, entity=1, slot_addr=2, timestamp=time.time())
        hud.update(sample, state, None)
        self.assertIsNone(hud._snapshot().hull_hot)
        hud.toast("Hull is at 50 percent", "hull",
                  hull_threshold=50.0)
        snap = hud._snapshot()
        self.assertEqual(snap.hull_hot, 50.0)
        self.assertIsNone(snap.hot_threshold)  # hull toast never lights a shield tick
        self.assertEqual(snap.toast_kind, "hull")
        # repair inside the 2-point band keeps the highlight; past 52 clears it
        for hull_ratio, want in ((0.515, 50.0), (0.53, None)):
            sample = esc.replace(sample, hull_ratio=hull_ratio)
            hud.update(sample, state, None)
            self.assertEqual(hud._snapshot().hull_hot, want)
        hud.toast("Hull is at 20 percent", "hull", hull_threshold=20.0)
        self.assertEqual(hud._snapshot().hull_hot, 20.0)
        hud.set_searching()
        snap = hud._snapshot()
        self.assertIsNone(snap.hull_hot)
        self.assertEqual(snap.hull_thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))

    def test_hud_overlay_state_transitions(self) -> None:
        cfg = esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))
        state = esc.make_state(cfg)
        state.baseline(1.0)
        hud = esc.HudOverlay(cfg)
        sample = esc.ShieldSample(ratio=0.238, hull_ratio=0.86, shield_max_mj=7195.0,
                                  hull_max=1000.0, entity=1, slot_addr=2, timestamp=time.time())
        hud.update(sample, state, None)
        snap = hud._snapshot()
        self.assertEqual(snap.mode, "live")
        self.assertTrue(snap.warning)
        self.assertFalse(snap.offline)
        self.assertEqual(snap.ticks, (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        hud.toast("Shields are at 20 percent", "warning", 20.0)
        snap = hud._snapshot()
        self.assertEqual(snap.hot_threshold, 20.0)
        self.assertGreater(snap.toast_until, time.monotonic())
        zero = esc.ShieldSample(ratio=0.0, hull_ratio=0.86, shield_max_mj=7195.0,
                                hull_max=1000.0, entity=1, slot_addr=2, timestamp=time.time())
        hud.update(zero, state, None)
        self.assertTrue(hud._snapshot().offline)
        hud.set_searching()
        snap = hud._snapshot()
        self.assertEqual(snap.mode, "searching")
        self.assertEqual(snap.toast_text, "")
        self.assertIsNone(snap.hot_threshold)


if __name__ == "__main__":
    unittest.main(verbosity=2)
