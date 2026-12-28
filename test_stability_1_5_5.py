# ED Shield Callout v1.5.5 stability regression tests - Copyright (C) 2026 Porkenbeans
# SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
"""Offline regression tests for the v1.5.5 stability and reliability update.

No game, no audio device and no real speech engine are needed: memory reads,
speech workers, the HUD, the tray icon, the voice picker process and the clock
are simulated.
"""
from __future__ import annotations

from dataclasses import replace
import contextlib
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import ed_shield_callout as esc
import test_ed_shield_callout as legacy

_REAL_SLEEP = time.sleep
_SHA = "b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae"
_BUILD = esc.BUILD_PROFILES[_SHA]
# Synthetic "offline" line for queue-priority tests. The default threshold
# ladder ends at 10%, so live collapses to 0% speak the 10% callout instead.
_OFFLINE = "Shields offline. Take evasive maneuvers."
# Lowest callout a burst to 0% speaks with the default 10% ladder.
_LOW_SHIELD = esc.DEFAULT_PHRASES["10"]


def _default_state(**overrides):
    raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
    raw.update(overrides)
    return esc.make_state(esc.validate_config(raw))


def _feed(state: esc.ThresholdState, *pcts: float, count: int = 1) -> list[str]:
    out: list[str] = []
    for pct in pcts:
        for _ in range(count):
            out.extend(state.update(pct / 100.0))
    return out


# ---------------------------------------------------------------------------
# 1. Failed memory reads (MemoryReadError) must not crash the reader
# ---------------------------------------------------------------------------


class _FlakyMemory:
    """Wrapper around FakeMemory that can fail selected reads on demand."""

    def __init__(self, inner: legacy.FakeMemory):
        self.inner = inner
        self.module_base = inner.module_base
        self.module_size = inner.module_size
        self.fail_read: object = lambda _addr, _size: False
        self.raise_exited = False

    def read(self, addr: int, size: int) -> bytes:
        if self.raise_exited:
            raise esc.ProcessExited("simulated process exit")
        if self.fail_read(addr, size):
            raise esc.MemoryReadError(f"simulated read failure 0x{addr:X}+{size}")
        return self.inner.read(addr, size)

    def write(self, addr: int, data: bytes) -> None:
        self.inner.write(addr, data)


class MemoryReadFailureTests(unittest.TestCase):
    def _tracker(self) -> tuple[legacy.World, _FlakyMemory, esc.ShieldMemoryReader]:
        world = legacy.World().build()
        flaky = _FlakyMemory(world.mem)
        world.mem = flaky  # type: ignore[assignment]
        tracker = esc.ShieldMemoryReader(flaky, _BUILD)
        tracker.RELOCK_INTERVAL_S = 0.0
        tracker.fuel_check_interval_s = 0.0
        return world, flaky, tracker

    def test_failed_cached_status_read_recovers_and_reacquires(self) -> None:
        world, flaky, tracker = self._tracker()
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        slot = tracker._status_slot
        self.assertEqual(slot, world.status_slab + 0x80)
        self.assertIsNotNone(tracker.live_status)
        # Fail exactly the cached StatusManager slot read: this used to hit
        # ``len(None)`` (TypeError) in _refresh_live_status.
        flaky.fail_read = lambda addr, _size: addr == slot
        sample = tracker.poll()
        self.assertIsNotNone(sample)
        self.assertTrue(tracker.locked)
        # The cached slot reference was invalidated and reacquired by the scan.
        self.assertEqual(tracker._status_slot, slot)
        self.assertIsNotNone(tracker.live_status)

    def test_unreadable_status_slab_does_not_crash_and_reacquires_later(self) -> None:
        world, flaky, tracker = self._tracker()
        self.assertIsNotNone(tracker.poll())
        self.assertIsNotNone(tracker.live_status)
        status_lo = world.status_slab
        status_hi = world.status_slab + 0x8000
        flaky.fail_read = lambda addr, _size: status_lo <= addr < status_hi
        sample = tracker.poll()
        # DefenceSystem read worked; the status probe failed cleanly instead of
        # raising. The cache was dropped and the fuel hint kept fuel validation
        # alive (using the Status.json fallback hint).
        self.assertIsNotNone(sample)
        self.assertTrue(tracker.locked)
        self.assertIsNone(tracker._status_slot)
        self.assertIsNone(tracker.live_status)
        # Once the memory is readable again, the next probe re-acquires it.
        flaky.fail_read = lambda _addr, _size: False
        self.assertIsNotNone(tracker.poll())
        self.assertEqual(tracker._status_slot, world.status_slab + 0x80)
        self.assertIsNotNone(tracker.live_status)
        self.assertAlmostEqual(tracker.live_status.fuel_main, 28.42, places=2)

    def test_process_exit_still_propagates_from_poll(self) -> None:
        _world, flaky, tracker = self._tracker()
        self.assertIsNotNone(tracker.poll())
        flaky.raise_exited = True
        with self.assertRaises(esc.ProcessExited):
            tracker.poll()

    def test_live_status_missing_slots_are_none_safe(self) -> None:
        world, _flaky, tracker = self._tracker()
        self.assertIsNotNone(tracker.poll())
        self.assertEqual(tracker._status_slot, world.status_slab + 0x80)
        # Invalidate the cached StatusManager slot (vtable zeroed) and move the
        # real instance elsewhere in the slab: refresh must not raise, must drop
        # the cached reference, and the rescan must reacquire the live slot.
        world.mem.write(world.status_slab + 0x80, b"\x00" * esc.STATUS_READ_SIZE)
        world.status_slot(world.status_slab, 0x480, fuel_main=28.42, fuel_res=0.63,
                          flags=(1 << 0) | (1 << 3))
        self.assertIsNotNone(tracker.poll())
        self.assertTrue(tracker.locked)
        self.assertEqual(tracker._status_slot, world.status_slab + 0x480)
        self.assertIsNotNone(tracker.live_status)
        self.assertAlmostEqual(tracker.live_status.fuel_main, 28.42, places=2)


# ---------------------------------------------------------------------------
# 2/3. Threshold rearm confirmation (single noisy sample must not rearm)
# ---------------------------------------------------------------------------


class RearmConfirmationTests(unittest.TestCase):
    def test_single_dip_does_not_arm_recovery(self) -> None:
        st = _default_state()
        self.assertEqual(_feed(st, 100.0), [])
        # Repeated isolated 70% single samples (each followed by a return to
        # 100%) must not re-arm recovery 100: one sample is not confirmation.
        self.assertEqual(_feed(st, 70.0, 100.0, 100.0, 70.0, 100.0, 100.0), [])
        self.assertNotIn(100.0, st.recovery_armed_list())
        # Two consecutive 70% samples confirm the lowest crossed callout (70%).
        self.assertEqual(_feed(st, 70.0, 70.0), ["Shields are at 70 percent"])
        self.assertIn(100.0, st.recovery_armed_list())
        self.assertEqual(_feed(st, 100.0, 100.0), ["Shields fully restored."])

    def test_single_spike_does_not_rearm_shield_warning(self) -> None:
        st = _default_state()
        self.assertEqual(_feed(st, 100.0, 84.0, 84.0), ["Shields are at 90 percent"])
        self.assertEqual(_feed(st, 93.0, 84.0, 84.0), [])
        self.assertEqual(_feed(st, 93.0, 93.0, 84.0, 84.0), ["Shields are at 90 percent"])

    def test_single_spike_does_not_rearm_hull_warning(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        hull = lambda *pcts: [p for pct in pcts for p in st.update_hull(pct / 100.0)]
        self.assertEqual(hull(84.0, 84.0), ["Hull is at 90 percent"])
        self.assertEqual(hull(93.0, 84.0, 84.0), [])
        self.assertEqual(hull(93.0, 93.0, 84.0, 84.0), ["Hull is at 90 percent"])

    def test_single_spike_does_not_rearm_recovery(self) -> None:
        st = _default_state()
        self.assertEqual(_feed(st, 100.0, 69.0, 69.0), ["Shields are at 70 percent"])
        self.assertEqual(_feed(st, 75.5, 75.5), ["Shields restored to 75 percent."])
        # One 72.5% sample (below 75 - 2) must not rearm recovery 75.
        self.assertEqual(_feed(st, 72.5, 75.5, 75.5), [])
        self.assertEqual(_feed(st, 72.5, 72.5, 75.5, 75.5), ["Shields restored to 75 percent."])

    def test_shields_down_rearm_needs_confirmation(self) -> None:
        st = _default_state(announce_down=True, down_epsilon=0.5)
        out = _feed(st, 100.0, 0.0, 0.0)
        self.assertEqual(out, ["Shields are at 10 percent", "Shields down"])
        # A single 3% sample is above 2.5% but must not rearm "Shields down".
        self.assertEqual(_feed(st, 3.0, 0.0, 0.0), [])
        self.assertEqual(_feed(st, 3.0, 3.0, 0.0, 0.0), ["Shields down"])

    def test_confirm_samples_one_keeps_immediate_rearm(self) -> None:
        st = esc.ThresholdState(thresholds=(75.0, 50.0), hull_thresholds=(75.0, 50.0),
                                recovery_thresholds=(75.0,), confirm_samples=1,
                                announce_down=True, down_epsilon=0.5)
        self.assertEqual(_feed(st, 100.0, 74.0), ["Shields are at 75 percent"])
        self.assertEqual(_feed(st, 78.0, 74.0), ["Shields are at 75 percent"])
        # 70% is below 75 - 2 (73): arms recovery 75 in one sample (the 75
        # warning is already discharged, so dropping to 70% is silent).
        self.assertEqual(_feed(st, 70.0), [])
        self.assertIn(75.0, st.recovery_armed_list())
        # Direct construction falls back to the no-period template phrase.
        self.assertEqual(_feed(st, 75.0), ["Shields restored to 75 percent"])
        self.assertEqual(_feed(st, 72.0), [])  # one sample below 73 re-arms immediately
        self.assertEqual(_feed(st, 75.0), ["Shields restored to 75 percent"])
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(st.update_hull(0.74), ["Hull is at 75 percent"])
        self.assertEqual(st.update_hull(0.78), [])
        self.assertEqual(st.update_hull(0.74), ["Hull is at 75 percent"])
        self.assertEqual(_feed(st, 0.0), ["Shields are at 50 percent", "Shields down"])

    def test_user_repro_sequences(self) -> None:
        # 100,70,100*2 -> no false "Shields fully restored."
        self.assertEqual(_feed(_default_state(), 100.0, 70.0, 100.0, 100.0), [])
        # 100,74*2,80,74*2 -> 80% speaks once (single 80% sample inside the band).
        self.assertEqual(_feed(_default_state(), 100.0, 74.0, 74.0, 80.0, 74.0, 74.0),
                         ["Shields are at 80 percent"])
        # 100,74*2,83*2,74*2 -> 80% speaks twice (83% re-arms 80, not 90).
        self.assertEqual(
            _feed(_default_state(), 100.0, 74.0, 74.0, 83.0, 83.0, 74.0, 74.0),
            ["Shields are at 80 percent", "Shields are at 80 percent"])
        # Bursts still announce only the lowest crossed threshold.
        self.assertEqual(
            _feed(_default_state(), 100.0, 49.0, 49.0, 24.0, 24.0, 9.0, 9.0, 0.0, 0.0),
            ["Shields are at 50 percent", "Shields are at 30 percent",
             "Shields are at 10 percent"])
        # Burst to zero then regeneration callouts.
        self.assertEqual(
            _feed(_default_state(), 100.0, 0.0, 0.0, 25.0, 25.0, 50.0, 50.0,
                  75.0, 75.0, 100.0, 100.0),
            ["Shields are at 10 percent",
             "Shields restored to 25 percent.", "Shields restored to 50 percent.",
             "Shields restored to 75 percent.", "Shields fully restored."])

    def test_clear_pending_discards_partial_confirmations_only(self) -> None:
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(_feed(st, 74.0), [])
        st.clear_pending()
        self.assertEqual(st.armed_list(), list(st.thresholds))  # armed preserved
        self.assertEqual(_feed(st, 74.0), [])       # pre-gap sample cannot count
        self.assertEqual(_feed(st, 74.0), ["Shields are at 80 percent"])
        # Same for hull.
        st.baseline(1.0, hull_ratio=1.0)
        self.assertEqual(st.update_hull(0.74), [])
        st.clear_pending()
        self.assertTrue(st.hull_baselined)
        self.assertEqual(st.update_hull(0.74), [])
        self.assertEqual(st.update_hull(0.74), ["Hull is at 80 percent"])
        # Same for recovery confirmation.
        st2 = _default_state()
        self.assertEqual(_feed(st2, 100.0, 70.0, 70.0), ["Shields are at 70 percent"])
        self.assertIn(75.0, st2.recovery_armed_list())
        self.assertEqual(_feed(st2, 75.0), [])
        st2.clear_pending()
        self.assertIn(75.0, st2.recovery_armed_list())  # rearm state preserved
        self.assertEqual(_feed(st2, 75.0), [])
        self.assertEqual(_feed(st2, 75.0), ["Shields restored to 75 percent."])

    def test_hull_user_repro_sequences(self) -> None:
        def run(*pcts: float) -> list[str]:
            st = _default_state()
            st.baseline(1.0, hull_ratio=1.0)
            out: list[str] = []
            for pct in pcts:
                out.extend(st.update_hull(pct / 100.0))
            return out

        self.assertEqual(run(74.0, 74.0, 80.0, 74.0, 74.0), ["Hull is at 80 percent"])
        self.assertEqual(run(74.0, 74.0, 83.0, 83.0, 74.0, 74.0),
                         ["Hull is at 80 percent", "Hull is at 80 percent"])
        self.assertEqual(run(74.0, 74.0, 49.0, 49.0, 24.0, 24.0, 9.0, 9.0),
                         ["Hull is at 80 percent", "Hull is at 50 percent",
                          "Hull is at 30 percent", "Hull is at 10 percent"])


# ---------------------------------------------------------------------------
# 4. Priority-aware speech queue
# ---------------------------------------------------------------------------


class _BlockingTTS(esc.PiperTts):
    """PiperTts with a controllable busy worker: the first line blocks until released."""

    def __init__(self, tmpdir: str, **kw):
        super().__init__(model_path=Path(tmpdir) / "fake.onnx",
                         pylibs_dir=Path(tmpdir),
                         worker_script=Path(tmpdir) / "worker.py",
                         log=lambda _m: None,
                         cache_dir=Path(tmpdir) / "cache", **kw)
        self.spoken: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self._calls = 0
        self._gate = threading.Event()

    def arm_gate(self) -> None:
        self._gate.clear()

    def _speak_sync(self, text: str, *, turn=None) -> bool:
        if not esc._begin_speech(self._cv, self._io_abort, turn):
            return False
        self._calls += 1
        self.spoken.append(text)
        if self._calls == 1:
            self.started.set()
            self.release.wait(timeout=8.0)
        elif self._gate.is_set():
            time.sleep(0.01)
        return True


class SpeechPriorityTests(unittest.TestCase):
    def _busy(self, **kw):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        tts = _BlockingTTS(td.name, **kw)
        tts.speak("blocker line", category=esc.ANNOUNCE_MANUAL)
        self.assertTrue(tts.started.wait(2.0))
        return tts

    def _drain(self, tts: _BlockingTTS) -> list[str]:
        tts.release.set()
        self.assertTrue(tts.wait_drained(timeout=5.0))
        tts.close(drain=False)
        return list(tts.spoken)

    def test_categories_are_structured_metadata_not_text(self) -> None:
        st = _default_state()
        self.assertEqual(st.update_announcements(1.0), [])  # baseline
        self.assertEqual(st.update_announcements(0.84), [])
        anns = st.update_announcements(0.84)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Shields are at 90 percent", esc.ANNOUNCE_SHIELD_WARNING)])
        anns = st.update_announcements(0.09)
        self.assertEqual(anns, [])
        anns = st.update_announcements(0.09)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Shields are at 10 percent", esc.ANNOUNCE_SHIELD_WARNING)])
        # Without a phrase entry, <=10 thresholds keep the countdown category.
        countdown = _default_state(phrases={}, thresholds=[10.0, 5.0])
        countdown.baseline(1.0)
        countdown.update_announcements(0.04)
        anns = countdown.update_announcements(0.04)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Shields are at 5 percent", esc.ANNOUNCE_SHIELD_COUNTDOWN)])
        st.baseline(1.0, hull_ratio=1.0)
        st.update_hull(0.84)
        anns = st.update_hull_announcements(0.84)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Hull is at 90 percent", esc.ANNOUNCE_HULL_WARNING)])
        st.update_hull(0.49)
        anns = st.update_hull_announcements(0.49)
        self.assertEqual([(a.text, a.category) for a in anns],
                         [("Hull is at 50 percent", esc.ANNOUNCE_CRITICAL_HULL)])
        # announce_down is the critical offline category.
        st2 = _default_state(announce_down=True)
        st2.baseline(1.0)
        anns = []
        for pct in (0.09, 0.09, 0.0, 0.0):
            anns.extend(st2.update_announcements(pct))
        cats = [(a.text, a.category) for a in anns]
        self.assertIn(("Shields are at 10 percent", esc.ANNOUNCE_SHIELD_WARNING), cats)
        self.assertIn(("Shields down", esc.ANNOUNCE_CRITICAL_OFFLINE), cats)

    def test_shields_offline_and_hull_warning_both_kept(self) -> None:
        # (A) shields 100 -> 0 while hull -> 74: both the 10% shield warning
        # and the 80% hull warning survive.
        state = _default_state()
        state.baseline(1.0, hull_ratio=1.0)
        anns: list[esc.Announcement] = []
        for pct in (0.0, 0.0):
            anns.extend(state.update_announcements(pct))
        for pct in (0.74, 0.74):
            anns.extend(state.update_hull_announcements(pct))
        self.assertEqual([a.category for a in anns],
                         [esc.ANNOUNCE_SHIELD_WARNING, esc.ANNOUNCE_HULL_WARNING])
        tts = self._busy()
        for ann in anns:
            tts.speak(ann.text, category=ann.category)
        self.assertEqual(self._drain(tts), [
            "blocker line",
            "Shields are at 10 percent",
            "Hull is at 80 percent",
        ])

    def test_routine_announcements_never_discard_pending_critical(self) -> None:
        tts = self._busy()
        # Critical lines arrive first so nothing supersedes them; the routine
        # lines that follow are queued alongside (not over) the criticals.
        tts.speak("Shields offline. Take evasive maneuvers.",
                  category=esc.ANNOUNCE_CRITICAL_OFFLINE)
        tts.speak("Hull 50 percent. Retreat recommended.",
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        tts.speak("Shields 75 percent", category=esc.ANNOUNCE_SHIELD_WARNING)
        tts.speak("Hull 75 percent.", category=esc.ANNOUNCE_HULL_WARNING)
        tts.speak("Shields restored to 50 percent.", category=esc.ANNOUNCE_SHIELD_RECOVERY)
        tts.speak("voice test", category=esc.ANNOUNCE_MANUAL)
        self.assertEqual(self._drain(tts), [
            "blocker line",
            "Shields offline. Take evasive maneuvers.",
            "Hull 50 percent. Retreat recommended.",
            "Shields 75 percent",
            "Hull 75 percent.",
            "Shields restored to 50 percent.",
            "voice test",
        ])

    def test_hull_warning_never_erases_shield_warning(self) -> None:
        tts = self._busy()
        tts.speak("Shields 50 percent", category=esc.ANNOUNCE_SHIELD_WARNING)
        tts.speak("Hull 75 percent.", category=esc.ANNOUNCE_HULL_WARNING)
        tts.speak("Shields 75 percent", category=esc.ANNOUNCE_SHIELD_WARNING)
        self.assertEqual(self._drain(tts), [
            "blocker line",
            "Shields 75 percent",   # newer shield warning supersedes the older shield one
            "Hull 75 percent.",     # hull warning untouched by shield speech
        ])

    def test_rapid_countdown_does_not_read_obsolete_values(self) -> None:
        # (B) rapid 90..10 decile cascade while the worker is stuck on one line:
        # each newer shield warning replaces the older queued ones.
        st = _default_state()
        st.baseline(1.0)
        anns: list[esc.Announcement] = []
        for pct in (0.84, 0.84, 0.74, 0.74, 0.64, 0.64, 0.54, 0.54, 0.44, 0.44,
                    0.34, 0.34, 0.24, 0.24, 0.14, 0.14, 0.04, 0.04):
            anns.extend(st.update_announcements(pct))
        self.assertEqual(len(anns), 9)
        self.assertEqual(anns[-1].text, "Shields are at 10 percent")
        self.assertEqual(anns[-1].category, esc.ANNOUNCE_SHIELD_WARNING)
        tts = self._busy()
        for ann in anns:
            tts.speak(ann.text, category=ann.category)
        self.assertEqual(self._drain(tts), ["blocker line", "Shields are at 10 percent"])

        # Stopping at 24% leaves only the newest decile warning.
        st2 = _default_state()
        st2.baseline(1.0)
        anns2: list[esc.Announcement] = []
        for pct in (0.84, 0.84, 0.74, 0.74, 0.64, 0.64, 0.54, 0.54,
                    0.44, 0.44, 0.34, 0.34, 0.24, 0.24):
            anns2.extend(st2.update_announcements(pct))
        tts2 = self._busy()
        for ann in anns2:
            tts2.speak(ann.text, category=ann.category)
        self.assertEqual(self._drain(tts2), ["blocker line", "Shields are at 30 percent"])

        # With announce_down enabled, the critical offline line supersedes all
        # queued routine shield warnings.
        st3 = _default_state(announce_down=True)
        st3.baseline(1.0)
        anns3: list[esc.Announcement] = []
        for pct in (0.54, 0.54, 0.34, 0.34, 0.14, 0.14, 0.0, 0.0):
            anns3.extend(st3.update_announcements(pct))
        self.assertEqual((anns3[-1].text, anns3[-1].category),
                         ("Shields down", esc.ANNOUNCE_CRITICAL_OFFLINE))
        tts3 = self._busy()
        for ann in anns3:
            tts3.speak(ann.text, category=ann.category)
        self.assertEqual(self._drain(tts3), ["blocker line", "Shields down"])

    def test_critical_hull_survives_burst_to_4_percent(self) -> None:
        # (C) hull 100 -> 4 while the worker is busy: the newest critical hull
        # warning replaces the older hull warnings.
        st = _default_state()
        st.baseline(1.0, hull_ratio=1.0)
        anns: list[esc.Announcement] = []
        for pct in (0.84, 0.84, 0.74, 0.74, 0.64, 0.64, 0.54, 0.54, 0.44, 0.44,
                    0.34, 0.34, 0.24, 0.24, 0.14, 0.14, 0.04, 0.04):
            anns.extend(st.update_hull_announcements(pct))
        self.assertEqual(anns[-1].text, "Hull is at 10 percent")
        self.assertEqual(anns[-1].category, esc.ANNOUNCE_CRITICAL_HULL)
        tts = self._busy()
        for ann in anns:
            tts.speak(ann.text, category=ann.category)
        self.assertEqual(self._drain(tts), ["blocker line", "Hull is at 10 percent"])

        # A 74 -> 49 hull sequence keeps only the critical 50% warning.
        st2 = _default_state()
        st2.baseline(1.0, hull_ratio=1.0)
        anns2: list[esc.Announcement] = []
        for pct in (0.74, 0.74, 0.49, 0.49):
            anns2.extend(st2.update_hull_announcements(pct))
        tts2 = self._busy()
        for ann in anns2:
            tts2.speak(ann.text, category=ann.category)
        self.assertEqual(self._drain(tts2),
                         ["blocker line", "Hull is at 50 percent"])

    def test_recovery_never_suppresses_pending_critical_hull(self) -> None:
        # (D) shield recovery while critical hull warnings are pending.
        tts = self._busy()
        tts.speak("Hull 50 percent. Retreat recommended.",
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        tts.speak("Shields restored to 75 percent.",
                  category=esc.ANNOUNCE_SHIELD_RECOVERY)
        tts.speak("Hull 25 percent.", category=esc.ANNOUNCE_CRITICAL_HULL)
        self.assertEqual(self._drain(tts), [
            "blocker line",
            "Hull 25 percent.",
            "Shields restored to 75 percent.",
        ])

    def test_same_text_manual_line_does_not_supersede_critical(self) -> None:
        # Proves categories are metadata: identical text with MANUAL category is
        # queued separately and cannot replace a critical offline alert.
        tts = self._busy()
        tts.speak("Shields offline. Take evasive maneuvers.",
                  category=esc.ANNOUNCE_CRITICAL_OFFLINE)
        tts.speak("Shields offline. Take evasive maneuvers.",
                  category=esc.ANNOUNCE_MANUAL)
        self.assertEqual(self._drain(tts), [
            "blocker line",
            "Shields offline. Take evasive maneuvers.",
            "Shields offline. Take evasive maneuvers.",
        ])

    def test_drop_stale_disabled_keeps_fifo_with_categories(self) -> None:
        tts = self._busy(drop_stale=False)
        tts.speak("Shields offline. Take evasive maneuvers.",
                  category=esc.ANNOUNCE_CRITICAL_OFFLINE)
        tts.speak("Hull 75 percent.", category=esc.ANNOUNCE_HULL_WARNING)
        tts.speak("voice test", category=esc.ANNOUNCE_MANUAL)
        self.assertEqual(self._drain(tts), [
            "blocker line",
            "Shields offline. Take evasive maneuvers.",
            "Hull 75 percent.",
            "voice test",
        ])

    def test_queue_is_bounded_under_flood(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = _BlockingTTS(td, drop_stale=True)
            try:
                tts.speak("blocker line", category=esc.ANNOUNCE_MANUAL)
                self.assertTrue(tts.started.wait(2.0))
                for i in range(200):
                    tts.speak(f"test {i}", category=esc.ANNOUNCE_MANUAL)
                self.assertLessEqual(len(tts._pending), esc.MAX_PENDING_SPEECH)
                tts.release.set()
                self.assertTrue(tts.wait_drained(timeout=5.0))
                self.assertEqual(tts.spoken, ["blocker line", "test 199"])
            finally:
                tts.release.set()
                tts.close(drain=False)

    def test_sapi_tts_uses_same_priority_queue(self) -> None:
        # Avoid launching PowerShell: stub the synchronous speech method.
        with tempfile.TemporaryDirectory() as td:
            tts = esc.SapiTts(voice="", log=lambda _m: None, drop_stale=True)
            started = threading.Event()
            release = threading.Event()
            spoken: list[str] = []

            def fake_sync(text: str, *, turn=None) -> bool:
                spoken.append(text)
                if len(spoken) == 1:
                    started.set()
                    release.wait(timeout=5.0)
                return True

            tts._speak_sync = fake_sync  # type: ignore[method-assign]
            try:
                tts.speak("blocker", category=esc.ANNOUNCE_MANUAL)
                self.assertTrue(started.wait(2.0))
                tts.speak("Shields offline. Take evasive maneuvers.",
                          category=esc.ANNOUNCE_CRITICAL_OFFLINE)
                tts.speak("Hull 75 percent.", category=esc.ANNOUNCE_HULL_WARNING)
                tts.speak("voice test", category=esc.ANNOUNCE_MANUAL)
                release.set()
                self.assertTrue(tts.wait_drained(timeout=5.0))
                self.assertEqual(spoken, [
                    "blocker",
                    "Shields offline. Take evasive maneuvers.",
                    "Hull 75 percent.",
                    "voice test",
                ])
            finally:
                release.set()
                tts.close(drain=False)

    def test_discard_pending_combat_keeps_playing_line_and_manual_speech(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = _BlockingTTS(td, drop_stale=False)
            try:
                tts.speak("Playing alert", category=esc.ANNOUNCE_SHIELD_WARNING)
                self.assertTrue(tts.started.wait(2.0))
                self.assertTrue(tts.has_pending_speech())
                tts.speak(_OFFLINE, category=esc.ANNOUNCE_CRITICAL_OFFLINE)
                tts.speak("voice test", category=esc.ANNOUNCE_MANUAL)
                tts.speak("Hull 75 percent.", category=esc.ANNOUNCE_HULL_WARNING)
                self.assertEqual(tts.discard_pending_combat(), 2)
                tts.release.set()
                self.assertTrue(tts.wait_drained(timeout=5.0))
                self.assertFalse(tts.has_pending_speech())
                self.assertEqual(tts.spoken, ["Playing alert", "voice test"])
            finally:
                tts.release.set()
                tts.close(drain=False)

    def test_has_pending_speech_ignores_prerender_only_work(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = _BlockingTTS(td)
            prerendering = threading.Event()
            finish_render = threading.Event()

            def hold_render(_text):
                prerendering.set()
                finish_render.wait(5.0)

            try:
                with mock.patch.object(tts, "_prerender_one", side_effect=hold_render):
                    tts.prerender(["background line"])
                    self.assertTrue(prerendering.wait(2.0))
                    self.assertFalse(tts.has_pending_speech())
                    tts.speak(_OFFLINE, category=esc.ANNOUNCE_CRITICAL_OFFLINE)
                    self.assertTrue(tts.has_pending_speech())
                    finish_render.set()
                    self.assertTrue(tts.started.wait(2.0))
                    self.assertTrue(tts.has_pending_speech())
                    tts.release.set()
                    self.assertTrue(tts.wait_drained(timeout=2.0))
                    self.assertFalse(tts.has_pending_speech())
            finally:
                finish_render.set()
                tts.release.set()
                tts.close(drain=False)

    def test_sapi_discard_pending_combat_keeps_playing_line_and_manual_speech(self) -> None:
        tts = esc.SapiTts(voice="", log=lambda _m: None, drop_stale=False)
        started = threading.Event()
        release = threading.Event()
        spoken: list[str] = []

        def fake_sync(text: str, *, turn=None) -> bool:
            spoken.append(text)
            if len(spoken) == 1:
                started.set()
                release.wait(timeout=5.0)
            return True

        tts._speak_sync = fake_sync  # type: ignore[method-assign]
        try:
            tts.speak("blocker", category=esc.ANNOUNCE_MANUAL)
            self.assertTrue(started.wait(2.0))
            self.assertTrue(tts.has_pending_speech())
            tts.speak(_OFFLINE, category=esc.ANNOUNCE_CRITICAL_OFFLINE)
            tts.speak("voice test", category=esc.ANNOUNCE_MANUAL)
            tts.speak("Hull 75 percent.", category=esc.ANNOUNCE_HULL_WARNING)
            self.assertEqual(tts.discard_pending_combat(), 2)
            release.set()
            self.assertTrue(tts.wait_drained(timeout=5.0))
            self.assertFalse(tts.has_pending_speech())
            self.assertEqual(spoken, ["blocker", "voice test"])
        finally:
            release.set()
            tts.close(drain=False)


# ---------------------------------------------------------------------------
# 5. Telemetry freshness tracker
# ---------------------------------------------------------------------------


class TelemetryFreshnessTests(unittest.TestCase):
    def test_timeout_scales_with_poll_rate(self) -> None:
        self.assertAlmostEqual(esc.telemetry_freshness_timeout_s(20.0), 1.0)
        self.assertAlmostEqual(esc.telemetry_freshness_timeout_s(100.0), 1.0)
        self.assertAlmostEqual(esc.telemetry_freshness_timeout_s(10.0), 1.0)
        self.assertAlmostEqual(esc.telemetry_freshness_timeout_s(1.0), 3.0)
        self.assertAlmostEqual(esc.telemetry_freshness_timeout_s(0.5), 6.0)
        self.assertEqual(esc.TelemetryFreshness.for_poll_rate(20.0).timeout_s, 1.0)

    def test_missing_before_any_valid_reading_never_goes_stale(self) -> None:
        fr = esc.TelemetryFreshness.for_poll_rate(20.0)
        for t in (0.0, 1.0, 5.0, 30.0):
            self.assertEqual(fr.check_missing(t), (False, None))
        self.assertFalse(fr.stale)

    def test_brief_gap_is_tolerated_without_flicker(self) -> None:
        fr = esc.TelemetryFreshness.for_poll_rate(20.0)
        self.assertEqual(fr.mark_valid(10.0), (False, None))
        for t in (10.05, 10.10, 10.20, 10.50, 10.95):
            just_stale, gap = fr.check_missing(t)
            self.assertFalse(just_stale)
            self.assertAlmostEqual(gap, t - 10.0)
        recovered, gap = fr.mark_valid(11.10)
        self.assertFalse(recovered)
        self.assertAlmostEqual(gap, 1.10)
        self.assertFalse(fr.stale)

    def test_stale_after_timeout_then_recovers(self) -> None:
        fr = esc.TelemetryFreshness.for_poll_rate(20.0)
        fr.mark_valid(10.0)
        just_stale, gap = fr.check_missing(10.99)
        self.assertFalse(just_stale)
        self.assertAlmostEqual(gap, 0.99)
        just_stale, gap = fr.check_missing(11.0)
        self.assertTrue(just_stale)
        self.assertAlmostEqual(gap, 1.0)
        self.assertTrue(fr.stale)
        # Only reports the transition once.
        just_stale, gap = fr.check_missing(11.1)
        self.assertFalse(just_stale)
        self.assertAlmostEqual(gap, 1.1)
        self.assertFalse(fr.check_missing(40.0)[0])
        recovered, gap = fr.mark_valid(40.5)
        self.assertTrue(recovered)
        self.assertAlmostEqual(gap, 30.5)
        self.assertFalse(fr.stale)
        fr.reset()
        self.assertIsNone(fr.last_valid_at)
        self.assertFalse(fr.stale)

    def test_long_gap_between_valid_readings_is_flagged_without_recovery(self) -> None:
        fr = esc.TelemetryFreshness.for_poll_rate(20.0)
        self.assertEqual(fr.mark_valid(10.0), (False, None))
        self.assertFalse(fr.last_gap_long)
        recovered, gap = fr.mark_valid(10.5)
        self.assertEqual((recovered, gap), (False, 0.5))
        self.assertFalse(fr.last_gap_long)
        # 2 s between two valid samples with no missing poll in between.
        recovered, gap = fr.mark_valid(12.5)
        self.assertFalse(recovered)              # no stale -> not a recovery
        self.assertAlmostEqual(gap, 2.0)
        self.assertTrue(fr.last_gap_long)
        self.assertFalse(fr.stale)
        recovered, gap = fr.mark_valid(12.75)   # short gap clears the flag
        self.assertFalse(recovered)
        self.assertAlmostEqual(gap, 0.25)
        self.assertFalse(fr.last_gap_long)
        # Exactly at the timeout counts as long.
        self.assertEqual(fr.mark_valid(13.75), (False, 1.0))
        self.assertTrue(fr.last_gap_long)
        fr.reset()
        self.assertFalse(fr.last_gap_long)


# ---------------------------------------------------------------------------
# 6. HUD poll-rate label, toast priority and config compatibility
# ---------------------------------------------------------------------------


class HudPriorityAndLabelTests(unittest.TestCase):
    def _cfg(self, **hud):
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["hud"].update(hud)
        return esc.validate_config(raw)

    def test_poll_hz_label_format(self) -> None:
        self.assertEqual(esc.format_poll_hz(20.0), "20")
        self.assertEqual(esc.format_poll_hz(10), "10")
        self.assertEqual(esc.format_poll_hz(12.5), "12.5")
        self.assertEqual(esc.format_poll_hz(1.0), "1")

    def test_hud_snapshot_uses_configured_poll_hz(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["poll_hz"] = 10.0
        cfg = esc.validate_config(raw)
        hud = esc.HudOverlay(cfg)
        self.assertEqual(hud._snapshot().poll_hz, 10.0)
        self.assertEqual(esc.HudSnapshot().poll_hz, 20.0)  # default remains 20 Hz

    @unittest.skipUnless(esc._PIL_AVAILABLE, "Pillow not installed")
    def test_render_hud_uses_snapshot_poll_hz(self) -> None:
        base = esc.HudSnapshot(mode="live", ratio=0.8, hull_ratio=0.9, shield_max_mj=1000.0,
                               ticks=(75.0, 50.0, 25.0, 10.0))
        frame20 = esc.render_hud(base, 1000.0, show_hull=True, toast_seconds=2.5)
        frame10 = esc.render_hud(esc.replace(base, poll_hz=10.0), 1000.0,
                                 show_hull=True, toast_seconds=2.5)
        frame125 = esc.render_hud(esc.replace(base, poll_hz=12.5), 1000.0,
                                  show_hull=True, toast_seconds=2.5)
        self.assertEqual(frame20.size, frame10.size)
        self.assertNotEqual(frame20.tobytes(), frame10.tobytes())
        self.assertNotEqual(frame10.tobytes(), frame125.tobytes())

    def test_most_important_toast_is_not_obscured(self) -> None:
        cfg = self._cfg()
        hud = esc.HudOverlay(cfg)
        hud.toast("Shields offline. Take evasive maneuvers.", "warning", threshold=0.0,
                  category=esc.ANNOUNCE_CRITICAL_OFFLINE)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, "Shields offline. Take evasive maneuvers.")
        self.assertEqual(snap.toast_priority, esc.ANNOUNCE_PRIORITY[esc.ANNOUNCE_CRITICAL_OFFLINE])
        # Routine hull warning cannot replace the critical offline toast.
        hud.toast("Hull 75 percent.", "hull", hull_threshold=75.0,
                  category=esc.ANNOUNCE_HULL_WARNING)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, "Shields offline. Take evasive maneuvers.")
        self.assertEqual(snap.toast_kind, "warning")
        # Even a critical hull toast does not outrank shields offline.
        hud.toast("Hull 50 percent. Retreat recommended.", "hull", hull_threshold=50.0,
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        self.assertEqual(hud._snapshot().toast_text,
                         "Shields offline. Take evasive maneuvers.")

    def test_shield_warning_beats_hull_warning_and_hull_critical_beats_shield_warning(self) -> None:
        hud = esc.HudOverlay(self._cfg())
        hud.toast("Shields 50 percent", "warning", threshold=50.0,
                  category=esc.ANNOUNCE_SHIELD_WARNING)
        hud.toast("Hull 75 percent.", "hull", hull_threshold=75.0,
                  category=esc.ANNOUNCE_HULL_WARNING)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, "Shields 50 percent")
        self.assertEqual(snap.hot_threshold, 50.0)
        # Critical hull (25% or lower... <= 50%) outranks a standard shield warning.
        hud.toast("Hull 50 percent. Retreat recommended.", "hull", hull_threshold=50.0,
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, "Hull 50 percent. Retreat recommended.")
        self.assertEqual(snap.toast_kind, "hull")
        self.assertEqual(snap.hull_hot, 50.0)
        self.assertEqual(snap.hot_threshold, 50.0)  # shield tick highlight untouched

    def test_recovery_does_not_replace_active_warning_but_replaces_countdown(self) -> None:
        hud = esc.HudOverlay(self._cfg())
        hud.toast("Shields 9 percent", "warning", threshold=9.0,
                  category=esc.ANNOUNCE_SHIELD_COUNTDOWN)
        hud.toast("Shields restored to 25 percent.", "recovery", threshold=25.0,
                  category=esc.ANNOUNCE_SHIELD_RECOVERY)
        self.assertEqual(hud._snapshot().toast_text, "Shields restored to 25 percent.")

        hud2 = esc.HudOverlay(self._cfg())
        hud2.toast("Warning, shields have dropped to 10 percent.", "warning", threshold=10.0,
                   category=esc.ANNOUNCE_SHIELD_WARNING)
        hud2.toast("Shields restored to 25 percent.", "recovery", threshold=25.0,
                   category=esc.ANNOUNCE_SHIELD_RECOVERY)
        self.assertEqual(hud2._snapshot().toast_text,
                         "Warning, shields have dropped to 10 percent.")

    def test_lower_priority_toast_applies_after_active_toast_expires(self) -> None:
        hud = esc.HudOverlay(self._cfg())
        hud.toast("Warning, shields have dropped to 25 percent.", "warning", threshold=25.0,
                  category=esc.ANNOUNCE_SHIELD_WARNING)
        with hud._lock:
            hud._state.toast_until = time.monotonic() - 0.01
        hud.toast("Shields restored to 25 percent.", "recovery", threshold=25.0,
                  category=esc.ANNOUNCE_SHIELD_RECOVERY)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, "Shields restored to 25 percent.")
        self.assertEqual(snap.toast_kind, "recovery")

    def test_hull_highlight_clear_waits_for_confirmed_rearm(self) -> None:
        cfg = self._cfg()
        state = _default_state()
        state.baseline(1.0, hull_ratio=1.0)
        hud = esc.HudOverlay(cfg)
        # Confirmed drop to 49% fires the 50% hull warning and disarms it.
        self.assertEqual(state.update_hull(0.49), [])
        self.assertEqual(state.update_hull(0.49),
                         ["Hull is at 50 percent"])
        hud.toast("Hull is at 50 percent", "hull", hull_threshold=50.0,
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        self.assertEqual(hud._snapshot().hull_hot, 50.0)
        # Single 53% repair spike: threshold not re-armed yet -> highlight stays.
        self.assertEqual(state.update_hull(0.53), [])
        hud.update(esc.ShieldSample(ratio=0.8, hull_ratio=0.53, shield_max_mj=1000.0,
                                    hull_max=1500.0, entity=1, slot_addr=2,
                                    timestamp=0.0), state, None)
        self.assertEqual(hud._snapshot().hull_hot, 50.0)
        # Second consecutive 53% sample confirms the re-arm -> highlight clears.
        self.assertEqual(state.update_hull(0.53), [])
        self.assertIn(50.0, state.hull_armed_list())
        hud.update(esc.ShieldSample(ratio=0.8, hull_ratio=0.53, shield_max_mj=1000.0,
                                    hull_max=1500.0, entity=1, slot_addr=2,
                                    timestamp=0.0), state, None)
        self.assertIsNone(hud._snapshot().hull_hot)

    def test_searching_clears_toast_state(self) -> None:
        hud = esc.HudOverlay(self._cfg())
        hud.toast("Hull 25 percent.", "hull", hull_threshold=25.0,
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        hud.set_searching()
        snap = hud._snapshot()
        self.assertEqual(snap.mode, "searching")
        self.assertEqual(snap.toast_text, "")
        self.assertEqual(snap.toast_priority, 0)
        self.assertIsNone(snap.hull_hot)
        self.assertEqual(snap.poll_hz, 20.0)

    def test_priority_blocked_toast_still_updates_indicator_highlights(self) -> None:
        hud = esc.HudOverlay(self._cfg())
        hud.toast(_OFFLINE, "warning", threshold=0.0,
                  category=esc.ANNOUNCE_CRITICAL_OFFLINE)
        # A lower-priority hull alert cannot replace the offline banner, but its
        # crossed 50% tick must still light up.
        hud.toast("Hull 50 percent. Retreat recommended.", "hull", hull_threshold=50.0,
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, _OFFLINE)
        self.assertEqual(snap.hot_threshold, 0.0)
        self.assertEqual(snap.hull_hot, 50.0)
        # Same for a lower-priority shield warning while hull critical is showing.
        hud2 = esc.HudOverlay(self._cfg())
        hud2.toast("Hull 50 percent. Retreat recommended.", "hull", hull_threshold=50.0,
                   category=esc.ANNOUNCE_CRITICAL_HULL)
        hud2.toast("Warning, shields have dropped to 25 percent.", "warning",
                   threshold=25.0, category=esc.ANNOUNCE_SHIELD_WARNING)
        snap2 = hud2._snapshot()
        self.assertEqual(snap2.toast_text, "Hull 50 percent. Retreat recommended.")
        self.assertEqual(snap2.hull_hot, 50.0)
        self.assertEqual(snap2.hot_threshold, 25.0)

    def test_clear_combat_alerts_clears_banner_and_highlights_but_stays_live(self) -> None:
        hud = esc.HudOverlay(self._cfg())
        state = _default_state()
        state.baseline(1.0, hull_ratio=1.0)
        sample = esc.ShieldSample(ratio=0.0, hull_ratio=0.49, shield_max_mj=1000.0,
                                  hull_max=1500.0, entity=1, slot_addr=2,
                                  timestamp=0.0)
        hud.update(sample, state, None)
        hud.toast(_OFFLINE, "warning", threshold=0.0,
                  category=esc.ANNOUNCE_CRITICAL_OFFLINE)
        hud.toast("Hull 50 percent. Retreat recommended.", "hull", hull_threshold=50.0,
                  category=esc.ANNOUNCE_CRITICAL_HULL)
        hud.clear_combat_alerts()
        snap = hud._snapshot()
        self.assertEqual(snap.mode, "live")
        self.assertEqual(snap.ratio, 0.0)
        self.assertEqual(snap.toast_text, "")
        self.assertEqual(snap.toast_kind, "")
        self.assertEqual(snap.toast_priority, 0)
        self.assertEqual(snap.toast_started, 0.0)
        self.assertEqual(snap.toast_until, 0.0)
        self.assertIsNone(snap.hot_threshold)
        self.assertIsNone(snap.hull_hot)
        # A fresh routine toast is accepted immediately once the old one was cleared.
        hud.toast("Shields 75 percent", "warning", threshold=75.0,
                  category=esc.ANNOUNCE_SHIELD_WARNING)
        snap = hud._snapshot()
        self.assertEqual(snap.toast_text, "Shields 75 percent")
        self.assertEqual(snap.hot_threshold, 75.0)


class ConfigCompatibilityTests(unittest.TestCase):
    def test_version_bumped(self) -> None:
        self.assertEqual(esc.APP_VERSION, "1.5.7")

    def test_minimal_legacy_config_gets_v155_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            cfg_path.write_text(json.dumps(
                {"thresholds": [80, 40], "tts": {"voice": "af_bella"}}), encoding="utf-8")
            args = esc.build_parser().parse_args(["--config", str(cfg_path)])
            cfg = esc.load_config(args)
        self.assertEqual((cfg.poll_hz, cfg.confirm_samples, cfg.rearm_band), (20.0, 2, 2.0))
        self.assertTrue(cfg.tts_drop_stale)
        self.assertEqual(cfg.tts_engine, "kokoro")
        self.assertEqual(cfg.hull_thresholds, esc.DEFAULT_HULL_THRESHOLDS)
        self.assertTrue(cfg.hud_enabled)
        state = esc.make_state(cfg)
        state.baseline(0.90)
        self.assertEqual(state.armed_list(), [80.0, 40.0])

    def test_default_config_unchanged_for_existing_keys(self) -> None:
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        cfg = esc.validate_config(raw)
        self.assertEqual(cfg.hull_thresholds,
                         (90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0))
        self.assertEqual(cfg.hull_phrase, "Hull is at {pct} percent")
        self.assertEqual(cfg.hull_phrases, {})
        self.assertEqual(cfg.poll_hz, 20.0)
        self.assertTrue(cfg.tts_drop_stale)


# ---------------------------------------------------------------------------
# 7. StatusWatcher journal caching and file lifecycle
# ---------------------------------------------------------------------------


class JournalCachingTests(unittest.TestCase):
    def _event(self, text: str) -> bytes:
        return (json.dumps({"event": text, "n": 1}) + "\n").encode("utf-8")

    def test_cached_journal_reads_appends_without_rescanning_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            j = d / "Journal.2026-01-01.log"
            j.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            scans = 0
            orig = w._latest_journal

            def counted():
                nonlocal scans
                scans += 1
                return orig()

            w._latest_journal = counted  # type: ignore[method-assign]
            self.assertEqual(w.poll_journal(), [])       # first call starts at EOF
            self.assertEqual(scans, 1)
            with open(j, "ab") as fh:
                fh.write(self._event("ShieldState"))
            self.assertEqual(w.poll_journal(), [{"event": "ShieldState", "n": 1}])
            self.assertEqual(scans, 1)                   # no directory rescan needed
            with open(j, "ab") as fh:
                fh.write(self._event("HullDamage"))
            self.assertEqual(w.poll_journal(), [{"event": "HullDamage", "n": 1}])
            self.assertEqual(scans, 1)

    def test_partial_line_is_completed_on_next_call(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            j = d / "Journal.2026-01-01.log"
            j.write_bytes(b"")
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            line = self._event("ShieldState")
            with open(j, "ab") as fh:
                fh.write(line[:9])
            self.assertEqual(w.poll_journal(), [])
            with open(j, "ab") as fh:
                fh.write(line[9:])
            self.assertEqual(w.poll_journal(), [{"event": "ShieldState", "n": 1}])

    def test_truncation_restarts_from_beginning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            j = d / "Journal.2026-01-01.log"
            j.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            with open(j, "ab") as fh:
                fh.write(self._event("ShieldState"))
            self.assertEqual(len(w.poll_journal()), 1)
            # Truncate in place to a shorter file holding a new event.
            j.write_bytes(self._event("Died"))
            self.assertEqual(w.poll_journal(), [{"event": "Died", "n": 1}])

    def test_replacement_same_name_restarts_from_beginning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            j = d / "Journal.2026-01-01.log"
            j.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            with open(j, "ab") as fh:
                fh.write(self._event("ShieldState"))
            self.assertEqual(len(w.poll_journal()), 1)
            tmp = d / "new.tmp"
            tmp.write_bytes(self._event("Resurrect") + b" " * 8)
            os.replace(tmp, j)
            self.assertEqual(w.poll_journal(), [{"event": "Resurrect", "n": 1}])

    def test_deletion_and_recreation_reads_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            j = d / "Journal.2026-01-02.log"
            j.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            j.unlink()
            self.assertEqual(w.poll_journal(), [])
            j.write_bytes(self._event("Loadout") + b"\n")
            self.assertEqual(w.poll_journal(), [{"event": "Loadout", "n": 1}])

    def test_rotation_to_new_journal_is_picked_up_from_start(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            old = d / "Journal.2026-01-01.log"
            old.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            w.JOURNAL_RESCAN_INTERVAL_S = 0.05
            self.assertEqual(w.poll_journal(), [])
            new = d / "Journal.2026-01-02.log"
            new.write_bytes(self._event("ShipyardSwap") + self._event("ShieldState"))
            # Windows does not reliably bump a directory's mtime on file
            # creation, so the bounded rescan must pick the rotation up on its
            # own (within one interval, without any external trigger).
            deadline = time.monotonic() + 2.0
            events = w.poll_journal()
            while not events and time.monotonic() < deadline:
                time.sleep(0.01)
                events = w.poll_journal()
            self.assertEqual([e["event"] for e in events], ["ShipyardSwap", "ShieldState"])
            self.assertEqual(w._journal_path, new)

    def test_directory_mtime_change_triggers_immediate_rescan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            old = d / "Journal.2026-01-01.log"
            old.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            new = d / "Journal.2026-01-02.log"
            new.write_bytes(self._event("ShieldState"))
            # Force a directory timestamp change (as a flushed filesystem would).
            st = d.stat()
            os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            self.assertEqual([e["event"] for e in w.poll_journal()], ["ShieldState"])

    def test_latest_journal_tie_breaks_by_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            old = d / "Journal.2026-01-01T100000.01.log"
            new = d / "Journal.2026-01-02T100000.01.log"
            old.write_bytes(self._event("Startup"))
            new.write_bytes(self._event("ShieldState"))
            same = old.stat().st_mtime_ns
            os.utime(new, ns=(same, same))
            w = esc.StatusWatcher(d)
            self.assertEqual(os.stat(old).st_mtime_ns, os.stat(new).st_mtime_ns)
            self.assertEqual(w._latest_journal(), new)

    def test_safety_rescan_checks_directory_when_interval_elapses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            j = d / "Journal.2026-01-01.log"
            j.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            calls = 0
            orig = w._latest_journal

            def counted():
                nonlocal calls
                calls += 1
                return orig()

            w._latest_journal = counted  # type: ignore[method-assign]
            w._journal_next_scan = time.monotonic() - 1.0
            self.assertEqual(w.poll_journal(), [])
            self.assertEqual(calls, 1)

    def test_rotation_drops_old_partial_instead_of_joining_it_to_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            old = d / "Journal.2026-01-01.log"
            new = d / "Journal.2026-01-02.log"
            old.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            # An unfinished record at the end of the old journal must not be
            # completed with bytes from the new journal.
            with old.open("ab") as stream:
                stream.write(b'{"event":"PartialSwap"}')
            new.write_bytes(b'\n' + self._event("Fileheader"))
            st = d.stat()
            os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events], ["Fileheader"])
            self.assertEqual(w._journal_path, new)
            # Nothing is delivered from the unfinished old line or replayed.
            self.assertEqual(w.poll_journal(), [])

    def test_rotation_after_old_file_disappears_reads_new_from_start(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            old = d / "Journal.2026-01-01.log"
            new = d / "Journal.2026-01-02.log"
            old.write_bytes(self._event("Startup"))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            old.unlink()
            new.write_bytes(self._event("ShipyardSwap") + self._event("Fileheader"))
            st = d.stat()
            os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events], ["ShipyardSwap", "Fileheader"])
            self.assertEqual(w._journal_path, new)
            self.assertEqual(w.poll_journal(), [])

    def test_missing_active_journal_skips_archive_until_a_newer_journal_appears(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            archived = d / "Journal.001.log"
            active = d / "Journal.002.log"
            archived.write_bytes(self._event("Died") + self._event("Loadout"))
            active.write_bytes(self._event("Fileheader"))
            os.utime(archived, (1700000000, 1700000000))
            os.utime(active, (1700000010, 1700000010))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            active.unlink()
            # Only an older archive remains: never replay its historical events.
            self.assertEqual(w.poll_journal(), [])
            st = d.stat()
            os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            self.assertEqual(w.poll_journal(), [])   # repeated scans stay quiet
            # A genuinely newer journal is still picked up from its start.
            new = d / "Journal.003.log"
            new.write_bytes(self._event("Fileheader") + self._event("Resurrect"))
            os.utime(new, (1700000020, 1700000020))
            self.assertEqual([e["event"] for e in w.poll_journal()],
                             ["Fileheader", "Resurrect"])
            self.assertEqual(w._journal_path, new)
            self.assertEqual(w.poll_journal(), [])

    def test_recreated_active_journal_after_archive_skip_reads_from_start(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            archived = d / "Journal.001.log"
            active = d / "Journal.002.log"
            archived.write_bytes(self._event("Died"))
            active.write_bytes(self._event("Fileheader"))
            os.utime(archived, (1700000000, 1700000000))
            os.utime(active, (1700000010, 1700000010))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            active.unlink()
            self.assertEqual(w.poll_journal(), [])   # older archive skipped
            active.write_bytes(self._event("Resurrect"))
            os.utime(active, (1700000015, 1700000015))
            self.assertEqual([e["event"] for e in w.poll_journal()], ["Resurrect"])
            self.assertEqual(w.poll_journal(), [])

    def test_archived_journal_touched_newer_does_not_hide_new_journal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            archived = d / "Journal.001.log"
            active = d / "Journal.002.log"
            archived.write_bytes(self._event("Died") + self._event("Loadout"))
            active.write_bytes(self._event("Fileheader"))
            os.utime(archived, (1700000000, 1700000000))
            os.utime(active, (1700000010, 1700000010))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            self.assertEqual(w._journal_path, active)

            active.unlink()
            self.assertEqual(w.poll_journal(), [])
            w._journal_next_scan = 0.0
            self.assertEqual(w.poll_journal(), [])   # archive still skipped

            new = d / "Journal.003.log"
            new.write_bytes(self._event("Fileheader") + self._event("ShipyardSwap"))
            os.utime(new, (1700000020, 1700000020))
            # Touch only the archive so it outranks the genuine new journal.
            os.utime(archived, (1700000030, 1700000030))
            self.assertEqual(w._latest_journal(), new)
            w._journal_next_scan = 0.0
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events], ["Fileheader", "ShipyardSwap"])
            self.assertEqual(w._journal_path, new)
            # No second write needed, and repeated forced scans deliver nothing
            # from the newer archive or duplicate the new journal's events.
            self.assertEqual(w.poll_journal(), [])
            for _ in range(3):
                w._journal_next_scan = 0.0
                self.assertEqual(w.poll_journal(), [])
            self.assertEqual(w._latest_journal(), new)

    def test_multiple_archives_newer_than_new_journal_do_not_hide_or_replay(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            archive1 = d / "Journal.001.log"
            archive2 = d / "Journal.002.log"
            active = d / "Journal.003.log"
            archive1.write_bytes(self._event("Died"))
            archive2.write_bytes(self._event("Loadout"))
            active.write_bytes(self._event("Fileheader"))
            os.utime(archive1, (1700000000, 1700000000))
            os.utime(archive2, (1700000010, 1700000010))
            os.utime(active, (1700000020, 1700000020))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            self.assertEqual(w._journal_path, active)

            active.unlink()
            self.assertEqual(w.poll_journal(), [])

            new = d / "Journal.004.log"
            new.write_bytes(self._event("Fileheader") + self._event("ShipyardSwap")
                            + self._event("Resurrect"))
            os.utime(new, (1700000030, 1700000030))
            # Both archived journals are artificially newer than the new one.
            os.utime(archive1, (1700000050, 1700000050))
            os.utime(archive2, (1700000040, 1700000040))
            self.assertEqual(w._latest_journal(), new)
            w._journal_next_scan = 0.0
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events],
                             ["Fileheader", "ShipyardSwap", "Resurrect"])
            self.assertEqual(w._journal_path, new)
            for _ in range(3):
                self.assertEqual(w.poll_journal(), [])
                w._journal_next_scan = 0.0
            self.assertEqual(w.poll_journal(), [])
            self.assertEqual(w._latest_journal(), new)

    def test_rotation_after_archive_touched_newer_delivers_old_tail_then_new(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            archived = d / "Journal.001.log"
            active = d / "Journal.002.log"
            archived.write_bytes(self._event("Died"))
            active.write_bytes(self._event("Fileheader"))
            os.utime(archived, (1700000000, 1700000000))
            os.utime(active, (1700000010, 1700000010))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            # Unread complete tail in the old journal before rotation.
            with open(active, "ab") as fh:
                fh.write(self._event("ShieldState"))
            os.utime(active, (1700000015, 1700000015))
            new = d / "Journal.003.log"
            new.write_bytes(self._event("Fileheader") + self._event("ShipyardSwap"))
            os.utime(new, (1700000020, 1700000020))
            os.utime(archived, (1700000090, 1700000090))   # archive now newest
            w._journal_next_scan = 0.0
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events],
                             ["ShieldState", "Fileheader", "ShipyardSwap"])
            self.assertEqual(w._journal_path, new)
            self.assertEqual(w.poll_journal(), [])

            # Rotate again after both old journals are touched only newer.
            with open(new, "ab") as fh:
                fh.write(self._event("HullDamage"))
            os.utime(new, (1700000025, 1700000025))
            newer = d / "Journal.004.log"
            newer.write_bytes(self._event("Fileheader") + self._event("Resurrect"))
            os.utime(newer, (1700000030, 1700000030))
            os.utime(archived, (1700000100, 1700000100))
            os.utime(active, (1700000095, 1700000095))
            w._journal_next_scan = 0.0
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events],
                             ["HullDamage", "Fileheader", "Resurrect"])
            self.assertEqual(w._journal_path, newer)
            w._journal_next_scan = 0.0
            self.assertEqual(w.poll_journal(), [])

    def test_recreated_active_journal_reads_from_start_even_when_archive_is_newer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            archived = d / "Journal.001.log"
            active = d / "Journal.002.log"
            archived.write_bytes(self._event("Died") + self._event("Loadout"))
            active.write_bytes(self._event("Fileheader"))
            os.utime(archived, (1700000000, 1700000000))
            os.utime(active, (1700000010, 1700000010))
            w = esc.StatusWatcher(d)
            self.assertEqual(w.poll_journal(), [])
            active.unlink()
            self.assertEqual(w.poll_journal(), [])
            self.assertTrue(w._journal_active_gone)

            # The archive is touched newer than the recreated active journal.
            os.utime(archived, (1700000090, 1700000090))
            active.write_bytes(self._event("Resurrect") + self._event("Loadout"))
            os.utime(active, (1700000015, 1700000015))
            w._journal_next_scan = 0.0
            events = w.poll_journal()
            self.assertEqual([e["event"] for e in events], ["Resurrect", "Loadout"])
            self.assertEqual(w._journal_path, active)
            self.assertFalse(w._journal_active_gone)
            for _ in range(2):
                w._journal_next_scan = 0.0
                self.assertEqual(w.poll_journal(), [])


# ---------------------------------------------------------------------------
# 8. Live-loop integration with a simulated clock and mocked subsystems
# ---------------------------------------------------------------------------


class FakeClock:
    """Deterministic monotonic/wall/perf clock; sleep advances virtual time."""

    def __init__(self, start: float = 1000.0):
        self.now = float(start)
        self.sleeps: list[float] = []
        self.yield_s = 0.0004  # a little real time so background loader threads run

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now

    def perf_counter(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if seconds > 0:
            self.now += seconds
        if self.yield_s:
            _REAL_SLEEP(self.yield_s)


class FakeTTS:
    def __init__(self, label: str, *, prewarm_ok: bool, clock: FakeClock,
                 close_log: list[tuple[float, str]]):
        self.label = label
        self.prewarm_ok = bool(prewarm_ok)
        self.clock = clock
        self.close_log = close_log
        self.spoken: list[tuple[str, str | None, float]] = []
        self.closed = False
        self.close_calls = 0
        self.prerender_calls: list[list[str]] = []

    def prewarm(self) -> bool:
        return self.prewarm_ok

    def prerender(self, phrases) -> None:
        self.prerender_calls.append(list(phrases))

    def speak(self, text: str, category: str | None = None) -> None:
        self.spoken.append((text, category, self.clock.now))

    def close(self, drain: bool = True, timeout: float = 0.0) -> None:
        self.closed = True
        self.close_calls += 1
        self.close_log.append((self.clock.now, self.label))


class FakeConsole:
    def __init__(self, harness: "LiveHarness", *, verbose: bool = False, quiet: bool = False,
                 log_path=None):
        self.h = harness
        self.verbose = verbose
        self.quiet = quiet
        self.log_path = log_path
        self.lines: list[str] = []
        self.announcements: list[tuple[str, float, str | None, float]] = []
        self.closed = False

    def info(self, msg: str) -> None:
        self.lines.append(str(msg))

    def warn(self, msg: str) -> None:
        self.lines.append("WARN: " + str(msg))

    def error(self, msg: str) -> None:
        self.lines.append("ERROR: " + str(msg))

    def debug(self, msg: str) -> None:
        self.lines.append("DEBUG: " + str(msg))

    def announce(self, text: str, value: float, label: str | None = None) -> None:
        self.announcements.append((text, value, label, self.h.clock.now))

    def close(self) -> None:
        self.closed = True


class FakeWatcher:
    def __init__(self, harness: "LiveHarness", journal_dir=None):
        self.h = harness
        self.journal_dir = journal_dir
        self.status = None

    def read_status(self) -> None:
        pass

    def poll_journal(self) -> list[dict]:
        return []

    def status_fuel_hint(self):
        return None


class FakeHud:
    def __init__(self, harness: "LiveHarness", cfg, *, log_info=None, log_warn=None,
                 on_moved=None):
        self.h = harness
        self.cfg = cfg
        self.on_moved = on_moved
        self.started = False
        self.closed = False
        self.pids: list[int | None] = []
        self.updates: list[tuple[float, float, float | None, int]] = []
        self.toasts: list[tuple[str, str, str | None, float | None, float | None]] = []
        self.searching_times: list[float] = []
        self.searching = True  # starts in the searching state
        self.move_mode = False

    def start(self) -> bool:
        self.started = True
        return True

    def update(self, sample, state, live) -> None:
        self.searching = False
        self.updates.append((self.h.clock.now, sample.ratio, sample.hull_ratio, sample.entity))

    def toast(self, text: str, kind: str, threshold=None, hull_threshold=None, *,
              category=None) -> None:
        self.toasts.append((text, kind, category, threshold, hull_threshold))

    def set_searching(self) -> None:
        if self.searching:
            return
        self.searching = True
        self.searching_times.append(self.h.clock.now)

    def set_game_pid(self, pid) -> None:
        self.pids.append(pid)

    def close(self) -> None:
        self.closed = True

    def toggle_move(self) -> None:
        self.move_mode = not self.move_mode

    def reset_position(self) -> None:
        pass

    def is_moving(self) -> bool:
        return self.move_mode


class FakeTray:
    def __init__(self, harness: "LiveHarness", **kw):
        self.h = harness
        self.kw = kw
        self.started = False
        self.closed = False
        self.statuses: list[tuple[float, str]] = []

    def start(self) -> bool:
        self.started = True
        return True

    def set_status(self, text: str) -> None:
        self.statuses.append((self.h.clock.now, text))

    def get_action(self):
        self.h.ticks += 1
        if self.h.ticks > 20000:
            raise AssertionError("simulated live loop did not terminate")
        return self.h.tray_actions(self.h)

    def stop(self) -> None:
        self.closed = True


class FakeProc:
    def __init__(self) -> None:
        self.pid = 4242
        self.module_base = legacy.MB
        self.module_size = legacy.MODULE_SIZE
        self.exe_path = "EliteDangerous64.exe"
        self.closed = False

    def alive(self) -> bool:
        return True

    def close(self) -> None:
        self.closed = True


class FakeTracker:
    def __init__(self, harness: "LiveHarness", proc, profile, *, log_info=None, log_debug=None):
        self.h = harness
        self.proc = proc
        self.profile = profile
        self.live_status = None
        self.fuel_check_interval_s = 0.5
        self.poll_count = 0
        self.relocks: list[str] = []

    def request_relock(self, reason: str) -> None:
        self.relocks.append(reason)

    def poll(self, fallback_hint=None):
        idx = self.poll_count
        self.poll_count += 1
        self.h.poll_counts.append(self.h.clock.now)
        result = self.h.script(self.h, idx, self.h.clock.now)
        if result == "exit":
            raise esc.ProcessExited("simulated exit")
        return result


class FakePopen:
    def __init__(self, harness: "LiveHarness", cmd, kw):
        self.h = harness
        self.cmd = cmd
        self.kw = kw
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self):
        self.h.on_picker_poll(self.h, self)
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if self.returncode is None:
            self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        if self.returncode is None:
            self.returncode = -9

    def wait(self, timeout=None):
        self.waited = True
        return self.returncode if self.returncode is not None else 0


class LiveHarness:
    """Runs the real ``run_live`` loop against a deterministic fake world."""

    def __init__(self, test: unittest.TestCase, script, *, quit_at: float = 1010.0,
                 new_engine_ok: bool = True, on_picker_poll=None):
        self.td = tempfile.TemporaryDirectory()
        test.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)
        self.clock = FakeClock(1000.0)
        raw = json.loads(json.dumps(esc.DEFAULT_CONFIG))
        raw["journal_dir"] = str(self.dir / "journal")
        (self.dir / "journal").mkdir()
        self.cfg_path = self.dir / "config.json"
        self.cfg_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        self.raw = raw
        self.args = esc.build_parser().parse_args(
            ["--config", str(self.cfg_path), "--tray"])
        self.cfg = esc.validate_config(json.loads(json.dumps(raw)))
        self.script = script
        self.quit_at = quit_at
        self.new_engine_ok = new_engine_ok

        def default_actions(h: "LiveHarness"):
            return "quit" if h.clock.now >= h.quit_at else None

        self.tray_actions = default_actions
        self.on_picker_poll = on_picker_poll or (lambda h, proc: None)
        self.console: FakeConsole | None = None
        self.hud: FakeHud | None = None
        self.tray: FakeTray | None = None
        self.proc = FakeProc()
        self.tts_instances: list[FakeTTS] = []
        self.make_tts_calls: list[tuple[str, str]] = []
        self.picker_procs: list[FakePopen] = []
        self.close_log: list[tuple[float, str]] = []
        self.poll_counts: list[float] = []
        self.ticks = 0
        self.result: int | None = None
        self.loader_threads: list[threading.Thread] = []

    def sample(self, ratio: float, hull: float = 1.0, entity: int = 0xAAAA):
        return esc.ShieldSample(ratio=ratio, hull_ratio=hull, shield_max_mj=7195.0,
                                hull_max=1500.0, entity=entity, slot_addr=0x2000,
                                timestamp=self.clock.time())

    def set_saved_voice(self, voice: str, engine: str = "kokoro") -> None:
        raw = json.loads(json.dumps(self.raw))
        raw["tts"]["voice"] = voice
        raw["tts"]["engine"] = engine
        self.cfg_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

    def _spawn_fake_popen(self, cmd, **kw) -> FakePopen:
        proc = FakePopen(self, cmd, kw)
        self.picker_procs.append(proc)
        return proc

    def log_text(self) -> str:
        return "\n".join(self.console.lines if self.console else [])

    def run(self) -> int:
        h = self
        real_picker_cls = esc.VoicePickerProcess

        class _ProcessMemory:
            @classmethod
            def open(cls, pid):
                return h.proc

        class _Console(FakeConsole):
            def __init__(self, *a, **kw):
                super().__init__(h, *a, **kw)
                h.console = self

        class _Hud(FakeHud):
            def __init__(self, cfg, **kw):
                super().__init__(h, cfg, **kw)
                h.hud = self

        class _Tray(FakeTray):
            def __init__(self, **kw):
                super().__init__(h, **kw)
                h.tray = self

        class _Watcher(FakeWatcher):
            def __init__(self, journal_dir=None):
                super().__init__(h, journal_dir)

        class _Tracker(FakeTracker):
            def __init__(self, proc, profile, **kw):
                super().__init__(h, proc, profile, **kw)

        def make_tts_fn(cfg, log=None):
            idx = len(h.tts_instances)
            ok = True if idx == 0 else h.new_engine_ok
            label = f"{cfg.tts_engine}/{cfg.tts_voice}"
            tts = FakeTTS(label, prewarm_ok=ok, clock=h.clock, close_log=h.close_log)
            h.tts_instances.append(tts)
            h.make_tts_calls.append((cfg.tts_engine, cfg.tts_voice))
            return tts

        def picker_factory(args):
            return real_picker_cls(args, popen=lambda cmd, **kw: h._spawn_fake_popen(cmd, **kw))

        with contextlib.ExitStack() as stack:
            def patch(name, value):
                stack.enter_context(mock.patch.object(esc, name, value))

            patch("time", h.clock)
            patch("Console", _Console)
            patch("TrayIcon", _Tray)
            patch("HudOverlay", _Hud)
            patch("StatusWatcher", _Watcher)
            patch("ShieldMemoryReader", _Tracker)
            patch("ProcessMemory", _ProcessMemory)
            patch("find_game_pids", lambda: [4242])
            patch("sha256_file", lambda path: _SHA)
            patch("make_tts", make_tts_fn)
            patch("VoicePickerProcess", picker_factory)
            patch("_is_windowless", lambda: False)
            h.result = esc.run_live(h.cfg, h.args)
        return h.result


class _ControlledTTS(_BlockingTTS):
    """Real Piper priority queue whose first line blocks until released."""

    def __init__(self, harness: LiveHarness, *, hold_first: bool = True):
        super().__init__(harness.dir, drop_stale=harness.cfg.tts_drop_stale)
        self.h = harness
        self._hold_first = hold_first and not harness.tts_instances
        self.close_times: list[float] = []
        if not self._hold_first:
            self.release.set()

    def prewarm(self) -> bool:
        if self._hold_first:
            self.speak("Previous line", category=esc.ANNOUNCE_MANUAL)
            return self.started.wait(2.0)
        return True

    def prerender(self, phrases) -> None:
        pass

    def close(self, drain: bool = True, timeout: float = 15.0) -> None:
        self.close_times.append(self.h.clock.now)
        super().close(drain=drain, timeout=timeout)


class _HeadlessHud(esc.HudOverlay):
    """Real HUD toast/indicator logic without creating a window."""

    def __init__(self, harness, cfg, **kwargs):
        super().__init__(cfg, **kwargs)

    def start(self) -> bool:
        return True


class _RecordingHud(_HeadlessHud):
    """HeadlessHud that keeps a snapshot per update for live-loop checks."""

    def __init__(self, harness, cfg, **kwargs):
        self.snapshots: list[tuple[int, esc.HudSnapshot]] = []
        super().__init__(harness, cfg, **kwargs)

    def update(self, sample, state, live) -> None:
        super().update(sample, state, live)
        self.snapshots.append((sample.entity, self._snapshot()))


class _JournalEventWatcher(FakeWatcher):
    """Emits one scripted journal event once the harness clock reaches its time."""

    def __init__(self, harness, journal_dir=None):
        super().__init__(harness, journal_dir)
        self._sent = False

    def poll_journal(self) -> list[dict]:
        h = self.h
        at = getattr(h, "journal_event_at", None)
        if at is not None and not self._sent and h.clock.now >= at:
            self._sent = True
            h.journal_event_sent = True
            return [dict(getattr(h, "journal_event", {"event": "Loadout"}))]
        return []


class LiveTelemetryLoopTests(unittest.TestCase):
    def test_missing_polls_stale_timeout_recovery_and_ship_change(self) -> None:
        def script(h: LiveHarness, idx: int, now: float):
            if idx <= 9:
                return h.sample(1.0, entity=0xAAAA)
            if idx <= 11:
                return None                      # 2 missed polls (~0.1 s): tolerated
            if idx <= 18:
                return h.sample(1.0, entity=0xAAAA)
            if idx == 19:
                return h.sample(0.74, entity=0xAAAA)  # single 74%: pending, not spoken
            if idx <= 619:
                return None                      # 600 missed polls = 30 s
            if idx <= 639:
                return h.sample(0.74, entity=0xAAAA)
            if idx == 640:
                return h.sample(0.49, entity=0xAAAA)  # single 49% on old ship: pending
            if idx <= 649:
                return h.sample(0.49, entity=0xBBBB)  # ship change -> silent re-baseline
            return h.sample(0.20, entity=0xBBBB)      # crosses 25% on the new ship

        h = LiveHarness(self, script, quit_at=1036.0)
        self.assertEqual(h.run(), 0)
        log = h.log_text()

        # (A) 1-2 missing polls: no stale flicker, no false announcements.
        self.assertEqual(len(h.hud.searching_times), 1, h.hud.searching_times)
        stale_at = h.hud.searching_times[0]
        self.assertGreaterEqual(stale_at, 1001.8)
        self.assertLessEqual(stale_at, 1002.2)
        self.assertNotIn("Waiting for fresh ship telemetry",
                         [t for _, t in h.tray.statuses if _ < 1001.5])
        self.assertIn("Waiting for fresh ship telemetry",
                      [t for _, t in h.tray.statuses])
        stale_status = next(t for t, s in h.tray.statuses
                            if s == "Waiting for fresh ship telemetry")
        self.assertGreaterEqual(stale_status, 1001.8)
        self.assertLessEqual(stale_status, 1002.2)

        # (B) during the 30 s gap the HUD stops receiving live updates and the
        # tray no longer shows a "- live" status for that period.
        before_gap = [u for u in h.hud.updates if u[0] < 1001.0]
        after_gap = [u for u in h.hud.updates if u[0] >= 1030.9]
        self.assertTrue(before_gap)
        self.assertTrue(after_gap)
        self.assertEqual(max(u[0] for u in h.hud.updates if u[0] < 1030.0),
                         max(u[0] for u in before_gap))
        live_in_gap = [t for t, s in h.tray.statuses
                       if 1002.5 <= t <= 1030.0 and s.endswith("- live")]
        self.assertEqual(live_in_gap, [])

        # (C) telemetry returns: auto recovery, live updates resume, logging once.
        self.assertEqual(log.count("Telemetry stale for"), 1)
        self.assertIn("Telemetry stale for", log)
        self.assertEqual(log.count("Telemetry recovered"), 1)
        self.assertRegex(log, r"Telemetry recovered after 30\.\d+s; live updates resumed\.")
        self.assertTrue(any(t >= 1030.95 and s.startswith("Shields 74.0% - live")
                            for t, s in h.tray.statuses))

        # Pending confirmation from before the gap was cleared: the first 74%
        # poll after the gap must not combine with the pre-gap single 74% poll.
        tts = h.tts_instances[0]
        spoken = [(text, cat, at) for text, cat, at in tts.spoken]
        self.assertEqual(spoken[0][0], "Shields are at 80 percent")
        self.assertEqual(spoken[0][1], esc.ANNOUNCE_SHIELD_WARNING)
        self.assertGreater(spoken[0][2], 1031.02)  # second post-gap 74% poll

        # (D) ship change: old pending 49% sample does not leak into the new ship;
        # the new ship is baselined silently and announces its own crossings.
        raw_spoken = [s[0] for s in spoken]
        self.assertNotIn("Shields are at 50 percent", raw_spoken)
        self.assertNotIn("Shields restored", " ".join(raw_spoken))
        self.assertIn("Player ship entity changed: 0xAAAA -> 0xBBBB; "
                      "thresholds re-baselined silently", log)
        self.assertEqual([(t, c) for t, c, _ in spoken[1:]],
                         [("Shields are at 20 percent",
                           esc.ANNOUNCE_SHIELD_WARNING)])
        self.assertGreater(spoken[1][2], 1032.5)
        hud_toasts = [(text, cat) for text, _k, cat, _t, _h in h.hud.toasts]
        self.assertEqual(hud_toasts, [
            ("Shields are at 80 percent", esc.ANNOUNCE_SHIELD_WARNING),
            ("Shields are at 20 percent", esc.ANNOUNCE_SHIELD_WARNING),
        ])

        # Clean shutdown closes everything.
        self.assertTrue(h.proc.closed)
        self.assertTrue(h.hud.closed)
        self.assertTrue(h.tray.closed)
        self.assertTrue(tts.closed)
        self.assertEqual(h.picker_procs, [])
        alive = [t.name for t in threading.enumerate()
                 if t.name in ("tts-loader", "tts-retire")]
        self.assertEqual(alive, [])


class LiveFollowupRegressionTests(unittest.TestCase):
    """Follow-up v1.5.5 regressions: voice-switch/ship-change interactions,
    session and game-exit cleanup, tray status with status_line off, stalls
    between valid readings, and independent HUD indicators."""

    def _controlled_factory(self, h: LiveHarness):
        orig_fake = globals()["FakeTTS"]

        def factory(label, **kw):
            idx = len(h.tts_instances)
            if idx == 0:
                tts = _ControlledTTS(h, hold_first=True)
                self.addCleanup(tts.release.set)
                return tts
            return orig_fake(label, **kw)

        return factory

    @staticmethod
    def _test_line(cfg) -> str:
        phrases = esc.make_state(cfg).all_phrases()[:3]
        return " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in phrases)

    def test_tray_refresh_tracks_readings_through_stale_and_recovery_when_status_line_off(self) -> None:
        def script(h: LiveHarness, i: int, now: float):
            if i == 0:
                return h.sample(1.0)
            if now < 1005.0:
                return None                       # missing polls -> stale at 1 s
            if now < 1012.0:
                return h.sample(0.25)
            return h.sample(0.60)

        h = LiveHarness(self, script, quit_at=1018.0)
        h.clock.yield_s = 0
        h.cfg = replace(h.cfg, status_line=False)
        self.assertEqual(h.run(), 0)
        log = h.log_text()

        self.assertEqual(log.count("Telemetry stale for"), 1)
        self.assertEqual(log.count("Telemetry recovered after"), 1)
        self.assertRegex(log, r"Telemetry recovered after 5\.\ds; live updates resumed\.")
        stale = [t for t, s in h.tray.statuses if s == "Waiting for fresh ship telemetry"]
        self.assertEqual(len(stale), 1)
        self.assertGreaterEqual(stale[0], 1000.95)
        self.assertEqual([t for t, s in h.tray.statuses
                          if 1001.2 <= t < 1004.9 and s.endswith("- live")], [])
        # Recovery puts a live status back, and the periodic status_interval_s
        # refresh keeps tracking later values even though console status is off.
        self.assertTrue(any(t >= 1004.9 and "25.0%" in s and s.endswith("- live")
                            for t, s in h.tray.statuses))
        self.assertTrue(any(t >= 1014.9 and "60.0%" in s and s.endswith("- live")
                            for t, s in h.tray.statuses))
        self.assertEqual(h.hud.updates[-1][1], 0.60)

    def test_long_gap_between_valid_readings_clears_pending_but_keeps_armed_state(self) -> None:
        def script(h: LiveHarness, i: int, now: float):
            if i == 0:
                return h.sample(1.0)
            if i <= 2:
                return h.sample(0.74)             # confirm -> 80% warning, disarm 90/80
            if i == 3:
                h.clock.now += 2.0                # loop stall, no poll returns None
                return h.sample(0.64)             # single pending 70% crossing
            if i <= 5:
                return h.sample(0.83)             # confirmed repair re-arms 80
            if i <= 7:
                return h.sample(0.74)             # confirms 80 again
            return h.sample(0.74)                 # stay above 73: no recovery line

        h = LiveHarness(self, script, quit_at=1003.0)
        self.assertEqual(h.run(), 0)
        log = h.log_text()
        self.assertEqual([a[0] for a in h.console.announcements],
                         ["Shields are at 80 percent", "Shields are at 80 percent"])
        self.assertLess(h.console.announcements[0][3], 1001.0)
        self.assertGreater(h.console.announcements[1][3], 1002.2)
        self.assertRegex(log, r"Telemetry gap of 2\.\ds between readings; "
                              r"pending confirmations cleared\.")
        self.assertEqual(log.count("pending confirmations cleared"), 1)
        self.assertNotIn("Telemetry stale", log)

    def test_ship_change_clears_real_hud_toast_and_threshold_highlights(self) -> None:
        def script(h: LiveHarness, i: int, now: float):
            if i == 0:
                return h.sample(1.0)
            if i <= 4:
                return h.sample(0.0, hull=0.49)
            return h.sample(1.0, entity=0xBBBB)

        h = LiveHarness(self, script, quit_at=1002.0)
        with mock.patch.dict(globals(), {"FakeHud": _RecordingHud}):
            self.assertEqual(h.run(), 0)
        hud = h.hud
        self.assertIsInstance(hud, _RecordingHud)
        old = [snap for ent, snap in hud.snapshots if ent == 0xAAAA and snap.ratio == 0.0]
        self.assertTrue(old)
        last_old = old[-1]
        self.assertEqual(last_old.toast_text, "Hull is at 50 percent")
        self.assertEqual(last_old.toast_priority,
                         esc.ANNOUNCE_PRIORITY[esc.ANNOUNCE_CRITICAL_HULL])
        self.assertEqual(last_old.hot_threshold, 10.0)
        self.assertEqual(last_old.hull_hot, 50.0)   # hull critical toast wins, tick lit
        new = [snap for ent, snap in hud.snapshots if ent == 0xBBBB]
        self.assertTrue(new)
        for snap in new:
            self.assertEqual(snap.ratio, 1.0)
            self.assertEqual(snap.mode, "live")
            self.assertEqual(snap.toast_text, "")
            self.assertEqual(snap.toast_priority, 0)
            self.assertIsNone(snap.hot_threshold)
            self.assertIsNone(snap.hull_hot)
        self.assertEqual([a[0] for a in h.console.announcements],
                         [_LOW_SHIELD, esc.DEFAULT_HULL_PHRASE.format(pct="50")])

    def test_voice_switch_defers_until_busy_old_voice_finishes_and_ship_change_purges_old_speech(self) -> None:
        released = {"done": False}

        def script(h: LiveHarness, i: int, now: float):
            if i == 0:
                return h.sample(1.0)
            if now < 1002.0:
                return h.sample(0.0)              # confirms offline on ship AAAA
            if now >= 1002.5 and not released["done"]:
                released["done"] = True
                h.tts_instances[0].release.set()
            if now < 1004.0:
                return h.sample(1.0, entity=0xBBBB)
            return h.sample(0.0, entity=0xBBBB)   # confirms offline on ship BBBB

        h = LiveHarness(self, script, quit_at=1007.0)

        def picker(harness, proc):
            if proc.returncode is None and harness.clock.now >= 1000.98:
                harness.set_saved_voice("bf_emma")
                proc.returncode = 0

        h.on_picker_poll = picker
        default_actions = h.tray_actions
        h.tray_actions = lambda ctx: "voice" if ctx.ticks == 6 else default_actions(ctx)
        with mock.patch.dict(globals(), {"FakeTTS": self._controlled_factory(h)}):
            self.assertEqual(h.run(), 0)
        log = h.log_text()
        old, new = h.tts_instances
        self.assertIsInstance(old, _ControlledTTS)
        self.assertTrue(released["done"])
        # Old ship's confirmed offline line was announced, then purged by the
        # ship change before it could start; only the manual blocker played.
        self.assertEqual(old.spoken, ["Previous line"])
        self.assertEqual([s[0] for s in new.spoken], [_LOW_SHIELD])
        self.assertEqual([a[0] for a in h.console.announcements], [_LOW_SHIELD, _LOW_SHIELD])
        # The voice switch waited until the old voice finished its current line.
        self.assertEqual(len(old.close_times), 1)
        self.assertGreaterEqual(old.close_times[0], 1002.5)
        self.assertLess(old.close_times[0], 1003.5)
        self.assertIn("Speech switched: Kokoro (open source) voice 'bf_emma'", log)
        self.assertIn("Player ship entity changed: 0xAAAA -> 0xBBBB", log)
        self.assertNotIn("keeping the previous speech engine", log)
        new_closes = [t for t, label in h.close_log if label == "kokoro/bf_emma"]
        self.assertTrue(new_closes and new_closes[0] >= 1006.9)
        self.assertEqual([t.name for t in threading.enumerate()
                          if t.name in ("tts-loader", "tts-retire")], [])

    def test_failed_load_during_busy_old_voice_keeps_working_engine(self) -> None:
        released = {"done": False}

        def script(h: LiveHarness, i: int, now: float):
            if i == 0:
                return h.sample(1.0)
            if now >= 1003.0 and not released["done"]:
                released["done"] = True
                h.tts_instances[0].release.set()
            return h.sample(0.0)

        def on_picker_poll(harness, proc):
            if proc.returncode is None and harness.clock.now >= 1000.98:
                harness.set_saved_voice("bf_emma")
                proc.returncode = 0

        h = LiveHarness(self, script, quit_at=1005.0, new_engine_ok=False,
                        on_picker_poll=on_picker_poll)
        default_actions = h.tray_actions
        h.tray_actions = lambda ctx: "voice" if ctx.ticks == 6 else default_actions(ctx)
        with mock.patch.dict(globals(), {"FakeTTS": self._controlled_factory(h)}):
            self.assertEqual(h.run(), 0)
        log = h.log_text()
        old, failed = h.tts_instances
        self.assertIsInstance(old, _ControlledTTS)
        self.assertTrue(released["done"])
        self.assertIn("The new voice could not start", log)
        self.assertIn("keeping the previous speech engine", log)
        self.assertNotIn("Speech switched:", log)
        self.assertTrue(failed.closed)
        # The busy engine kept playing; its queued confirmed alert was not cut.
        self.assertEqual(old.spoken, ["Previous line", _LOW_SHIELD])
        self.assertEqual([a[0] for a in h.console.announcements], [_LOW_SHIELD])
        self.assertEqual(len(old.close_times), 1)
        self.assertGreaterEqual(old.close_times[0], 1004.9)

    def test_journal_relock_clears_combat_toast_and_queued_speech_but_keeps_manual(self) -> None:
        def script(h: LiveHarness, i: int, now: float):
            if i == 0:
                return h.sample(1.0)
            if not getattr(h, "journal_event_sent", False):
                return h.sample(0.0)
            if not h.tts_instances[0].release.is_set():
                h.tts_instances[0].release.set()
            return h.sample(1.0)

        h = LiveHarness(self, script, quit_at=1004.0)
        h.journal_event_at = 1000.98
        h.journal_event = {"event": "Loadout", "Ship": "Python", "ShipName": "Test"}
        default_actions = h.tray_actions
        h.tray_actions = lambda ctx: "test" if ctx.ticks == 8 else default_actions(ctx)
        with mock.patch.dict(globals(), {
            "FakeTTS": self._controlled_factory(h),
            "FakeHud": _HeadlessHud,
            "FakeWatcher": _JournalEventWatcher,
        }):
            self.assertEqual(h.run(), 0)
        old = h.tts_instances[0]
        self.assertIsInstance(old, _ControlledTTS)
        log = h.log_text()
        self.assertIn('Journal: Loadout (Python "Test") -> relocking, re-baselining', log)
        # Offline was queued behind the busy manual line and the manual test
        # line behind it: the journal relock drops only the combat line.
        self.assertEqual(old.spoken, ["Previous line", self._test_line(h.cfg)])
        self.assertEqual([a[0] for a in h.console.announcements], [_LOW_SHIELD])
        snap = h.hud._snapshot()
        self.assertEqual(snap.ratio, 1.0)
        self.assertEqual(snap.mode, "live")
        self.assertEqual(snap.toast_text, "")
        self.assertIsNone(snap.hot_threshold)
        self.assertIsNone(snap.hull_hot)

    def test_game_exit_clears_queued_combat_speech_but_keeps_manual(self) -> None:
        state = {"exit": False, "released": False}

        def script(h: LiveHarness, i: int, now: float):
            if not state["exit"]:
                if i == 0:
                    return h.sample(1.0)
                if now >= 1001.0:
                    state["exit"] = True
                    return "exit"
                return h.sample(0.0)
            if not state["released"]:
                state["released"] = True
                h.tts_instances[0].release.set()
            return h.sample(1.0)

        h = LiveHarness(self, script, quit_at=1003.0)
        default_actions = h.tray_actions
        h.tray_actions = lambda ctx: "test" if ctx.ticks == 8 else default_actions(ctx)
        with mock.patch.dict(globals(), {"FakeTTS": self._controlled_factory(h)}):
            self.assertEqual(h.run(), 0)
        old = h.tts_instances[0]
        self.assertIsInstance(old, _ControlledTTS)
        log = h.log_text()
        self.assertIn("EliteDangerous64.exe exited (pid 4242).", log)
        self.assertGreaterEqual(log.count("Attached: pid=4242"), 2)
        self.assertEqual(old.spoken, ["Previous line", self._test_line(h.cfg)])
        self.assertEqual([a[0] for a in h.console.announcements], [_LOW_SHIELD])
        self.assertTrue(any(1000.95 <= t <= 1001.2 for t in h.hud.searching_times),
                        h.hud.searching_times)
        self.assertEqual(h.hud.updates[-1][1], 1.0)


class LiveVoicePickerTests(unittest.TestCase):
    def test_picker_stays_open_30s_while_monitoring_speech_and_hud_continue(self) -> None:
        state = {"voice_actions": 0}

        def script(h: LiveHarness, idx: int, now: float):
            if now < 1002.5:
                return h.sample(1.0)
            if now < 1005.0:
                return h.sample(0.74)   # confirms 80% warning #1
            if now < 1007.5:
                return h.sample(0.84)   # repair re-arms 80
            if now < 1010.0:
                return h.sample(0.74)   # confirms 80% warning #2
            if now < 1012.5:
                return h.sample(0.84)   # repair re-arms 80
            if now < 1015.0:
                return h.sample(0.74)   # confirms 80% warning #3
            if now < 1022.0:
                return h.sample(0.84)   # stays above 82
            if now < 1032.0:
                return h.sample(0.94)   # re-arms 90
            if now < 1034.0:
                return h.sample(0.84)   # confirms 90 after the switch
            return h.sample(0.60)       # crosses 80 and 70; 60/50 stay armed

        def tray_actions(h: LiveHarness):
            now = h.clock.now
            if now >= h.quit_at:
                return "quit"
            if state["voice_actions"] == 0 and now >= 1002.0:
                state["voice_actions"] += 1
                return "voice"
            if state["voice_actions"] == 1 and now >= 1010.0:
                state["voice_actions"] += 1
                return "voice"      # must be refused: picker already open
            return None

        def on_picker_poll(h: LiveHarness, proc: FakePopen):
            if proc.returncode is None and h.clock.now >= 1032.0:
                h.set_saved_voice("bf_emma")
                proc.returncode = 0

        h = LiveHarness(self, script, quit_at=1038.0, on_picker_poll=on_picker_poll)
        h.tray_actions = tray_actions
        self.assertEqual(h.run(), 0)
        log = h.log_text()

        # Picker opened once, asynchronously, and stayed open for 30 s.
        self.assertEqual(len(h.picker_procs), 1)
        picker = h.picker_procs[0]
        self.assertFalse(picker.terminated)
        self.assertIn("--pick-voice", picker.cmd)
        self.assertIn("ED_SHIELD_CONSOLE_HOLD", picker.kw.get("env", {}))
        self.assertIn("Opening the voice picker...", log)
        self.assertIn("live monitoring continues while it is open", log)
        self.assertIn("The voice picker is already open.", log)

        # Monitoring, HUD updates, tray statuses and announcements kept running
        # with the OLD engine while the picker was open (1002..1032).
        during = [u for u in h.hud.updates if 1002.0 <= u[0] < 1032.0]
        self.assertGreater(len(during), 500)
        self.assertGreater(len({round(u[1], 3) for u in during}), 3)
        live_during = [(t, s) for t, s in h.tray.statuses if 1002.0 <= t < 1032.0]
        self.assertTrue(any(s.endswith("- live") for _, s in live_during))
        self.assertTrue(any(s.startswith("Shields 84.0% - live") for _, s in live_during))
        self.assertTrue(any(s.startswith("Shields 94.0% - live") for _, s in live_during))

        old, new = h.tts_instances
        self.assertEqual(len(h.tts_instances), 2)
        self.assertEqual(h.make_tts_calls, [("kokoro", "af_bella"), ("kokoro", "bf_emma")])
        old_spoken = [s for s in old.spoken if s[2] < 1025.0]
        self.assertEqual([(t, c) for t, c, _ in old_spoken],
                         [("Shields are at 80 percent", esc.ANNOUNCE_SHIELD_WARNING)] * 3)
        self.assertTrue(all(1002.5 < at < 1016.0 for _, _, at in old_spoken))
        # The 80% callouts around 1002.5, 1007.5 and 1012.5 all happened while
        # the picker was open, through the old engine.
        self.assertTrue(all(s.startswith("Shields are at 80 percent")
                            for s, *_ in h.console.announcements[:3]))
        self.assertIn("Speech switched: Kokoro (open source) voice 'bf_emma'", log)
        self.assertIn("Voice updated: engine=kokoro, voice=bf_emma.", log)

        # After the picker closed and the new engine was prepared in the
        # background, new announcements use the new engine. The 94% stretch
        # re-armed 90%; the post-switch 84% drop confirms 90%, then 60%
        # crosses 80%, 70% and 60% while 50% stays armed.
        self.assertEqual([(t, c) for t, c, _ in new.spoken],
                         [("Shields are at 90 percent", esc.ANNOUNCE_SHIELD_WARNING),
                          ("Shields are at 60 percent", esc.ANNOUNCE_SHIELD_WARNING)])
        self.assertGreater(new.spoken[0][2], 1032.0)
        self.assertLess(new.spoken[0][2], 1034.0)
        self.assertGreater(new.spoken[1][2], 1034.0)
        self.assertEqual([s[0] for s in old.spoken],
                         ["Shields are at 80 percent"] * 3)

        # Old engine was retired only after the new one was ready; new engine
        # closed at shutdown.
        old_closes = [t for t, label in h.close_log if label == "kokoro/af_bella"]
        new_closes = [t for t, label in h.close_log if label == "kokoro/bf_emma"]
        self.assertTrue(old_closes and new_closes)
        self.assertGreater(old_closes[0], 1031.9)
        self.assertLess(old_closes[0], 1034.0)
        self.assertGreaterEqual(new_closes[0], 1037.9)
        self.assertTrue(h.hud.closed and h.tray.closed and old.closed and new.closed)

    def test_failed_new_engine_keeps_previous_voice(self) -> None:
        def script(h: LiveHarness, idx: int, now: float):
            if now < 1003.0:
                return h.sample(1.0)
            return h.sample(0.74)

        def tray_actions(h: LiveHarness):
            if h.clock.now >= h.quit_at:
                return "quit"
            if len(h.picker_procs) == 0 and h.clock.now >= 1001.0:
                return "voice"
            return None

        def on_picker_poll(h: LiveHarness, proc: FakePopen):
            if proc.returncode is None and h.clock.now >= 1002.0:
                h.set_saved_voice("bf_emma")
                proc.returncode = 0

        h = LiveHarness(self, script, quit_at=1006.0, new_engine_ok=False,
                        on_picker_poll=on_picker_poll)
        h.tray_actions = tray_actions
        self.assertEqual(h.run(), 0)
        log = h.log_text()
        self.assertIn("The new voice could not start", log)
        self.assertIn("keeping the previous speech engine", log)
        self.assertNotIn("Speech switched:", log)
        old, failed = h.tts_instances
        self.assertEqual(len(h.tts_instances), 2)
        self.assertTrue(failed.closed)         # failed engine was cleaned up
        self.assertIn("Shields are at 80 percent",
                      [s[0] for s in old.spoken if s[2] >= 1003.0])
        self.assertTrue(old.closed)
        # Old engine was kept through the failure, only closed at shutdown.
        old_close_times = [t for t, label in h.close_log if label == "kokoro/af_bella"]
        self.assertTrue(old_close_times)
        self.assertGreaterEqual(old_close_times[0], 1005.9)

    def test_quit_with_picker_open_terminates_picker_and_cleans_up(self) -> None:
        def script(h: LiveHarness, idx: int, now: float):
            return h.sample(1.0)

        def tray_actions(h: LiveHarness):
            if h.clock.now >= h.quit_at:
                return "quit"
            if len(h.picker_procs) == 0 and h.clock.now >= 1001.0:
                return "voice"
            return None

        h = LiveHarness(self, script, quit_at=1004.0)
        h.tray_actions = tray_actions
        self.assertEqual(h.run(), 0)
        self.assertEqual(len(h.picker_procs), 1)
        picker = h.picker_procs[0]
        self.assertTrue(picker.terminated)
        self.assertTrue(picker.waited)
        self.assertTrue(h.hud.closed)
        self.assertTrue(h.tray.closed)
        self.assertTrue(h.tts_instances[0].closed)
        self.assertTrue(h.proc.closed)
        self.assertNotIn("Voice picker exited with code -15", h.log_text())
        # No lingering loader/retire threads.
        alive = [t.name for t in threading.enumerate()
                 if t.name in ("tts-loader", "tts-retire")]
        self.assertEqual(alive, [])


    def test_picker_launch_failure_is_logged_and_retryable(self) -> None:
        def script(h: LiveHarness, idx: int, now: float):
            return h.sample(1.0)

        def tray_actions(h: LiveHarness):
            if h.clock.now >= h.quit_at:
                return "quit"
            # One "voice" request around 1001.0 and another around 1002.0.
            if len(h.picker_procs) == 0 and h.clock.now >= 1001.0 + h.missing_voice_attempts \
                    and h.missing_voice_attempts < 2:
                h.missing_voice_attempts += 1
                return "voice"
            return None

        h = LiveHarness(self, script, quit_at=1004.0)
        h.missing_voice_attempts = 0
        orig = h._spawn_fake_popen
        calls = {"n": 0}

        def flaky(cmd, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("simulated console failure")
            return orig(cmd, **kw)

        h._spawn_fake_popen = flaky  # type: ignore[method-assign]
        h.tray_actions = tray_actions
        self.assertEqual(h.run(), 0)
        log = h.log_text()
        self.assertEqual(calls["n"], 2)
        self.assertIn("Could not open the voice picker: simulated console failure", log)
        self.assertEqual(len(h.picker_procs), 1)
        self.assertIn("Opening the voice picker...", log)
        self.assertIn("--pick-voice", h.picker_procs[0].cmd)
        # Still open at quit, so the clean shutdown terminates it.
        self.assertTrue(h.picker_procs[0].terminated)
        self.assertTrue(h.hud.closed and h.tray.closed and h.tts_instances[0].closed)


# ---------------------------------------------------------------------------
# 9. Direct unit tests: VoicePickerProcess, SpeechEngineLoader
# ---------------------------------------------------------------------------


class _PickerProc:
    def __init__(self, rc: int | None = None, wait_plan=None):
        self.returncode = rc
        self.wait_plan = list(wait_plan or [])
        self.calls: list[object] = []
        self.terminated = False
        self.killed = False

    def poll(self):
        self.calls.append("poll")
        return self.returncode

    def terminate(self) -> None:
        self.calls.append("terminate")
        self.terminated = True

    def kill(self) -> None:
        self.calls.append("kill")
        self.killed = True

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        if self.wait_plan:
            action = self.wait_plan.pop(0)
            if isinstance(action, BaseException):
                raise action
            return action
        return 0


class VoicePickerProcessTests(unittest.TestCase):
    def _args(self):
        return esc.build_parser().parse_args(["--config", "cfg.json"])

    def test_start_is_non_blocking_single_instance_and_polls_exit_once(self) -> None:
        made: list[tuple[list[str], dict, _PickerProc]] = []

        def popen(cmd, **kw):
            proc = _PickerProc()
            made.append((cmd, kw, proc))
            return proc

        picker = esc.VoicePickerProcess(self._args(), popen=popen)
        self.assertFalse(picker.active)
        self.assertIsNone(picker.poll())          # nothing open yet
        self.assertTrue(picker.start())
        self.assertTrue(picker.active)
        self.assertFalse(picker.start())          # already open: refused, no 2nd launch
        self.assertEqual(len(made), 1)
        cmd, kw, proc = made[0]
        self.assertIn("--pick-voice", cmd)
        self.assertEqual(cmd[cmd.index("--config") + 1], str(Path("cfg.json").resolve()))
        self.assertEqual(kw["cwd"], str(esc.SCRIPT_DIR))
        self.assertEqual(kw["env"].get("ED_SHIELD_CONSOLE_HOLD"), "1")
        self.assertIsNone(picker.poll())          # still running
        self.assertTrue(picker.active)
        proc.returncode = 0
        self.assertEqual(picker.poll(), 0)        # exit reported once
        self.assertIsNone(picker.poll())
        self.assertFalse(picker.active)
        self.assertTrue(picker.start())           # reusable after it closed
        self.assertEqual(len(made), 2)

    def test_start_failure_leaves_picker_inactive(self) -> None:
        def popen(cmd, **kw):
            raise OSError("no console")

        picker = esc.VoicePickerProcess(self._args(), popen=popen)
        with self.assertRaises(OSError):
            picker.start()
        self.assertFalse(picker.active)
        self.assertIsNone(picker.poll())

    def test_terminate_escalates_to_kill_after_timeout(self) -> None:
        proc = _PickerProc(wait_plan=[subprocess.TimeoutExpired("cmd", 1.0), 0])
        picker = esc.VoicePickerProcess(self._args(), popen=lambda c, **k: proc)
        self.assertTrue(picker.start())
        picker.terminate()
        self.assertTrue(proc.terminated)
        self.assertTrue(proc.killed)
        self.assertFalse(picker.active)
        self.assertEqual([c for c in proc.calls if c != "poll"],
                         ["terminate", ("wait", 1.0), "kill", ("wait", 1.0)])
        proc.calls.clear()
        picker.terminate()                        # idempotent no-op
        self.assertEqual(proc.calls, [])

    def test_terminate_does_not_signal_already_exited_picker(self) -> None:
        proc = _PickerProc(rc=0)
        picker = esc.VoicePickerProcess(self._args(), popen=lambda c, **k: proc)
        picker.start()
        picker.terminate()
        self.assertFalse(proc.terminated)
        self.assertFalse(proc.killed)
        self.assertFalse(picker.active)

    def test_terminate_swallows_double_wait_timeout(self) -> None:
        proc = _PickerProc(wait_plan=[subprocess.TimeoutExpired("cmd", 1.0),
                                      subprocess.TimeoutExpired("cmd", 1.0)])
        picker = esc.VoicePickerProcess(self._args(), popen=lambda c, **k: proc)
        picker.start()
        picker.terminate()                        # must not raise
        self.assertTrue(proc.terminated and proc.killed)
        self.assertFalse(picker.active)


class _Engine:
    def __init__(self, *, prewarm: bool = True, prewarm_gate: threading.Event | None = None):
        self.prewarm_ok = prewarm
        self.prewarm_gate = prewarm_gate
        self.entered = threading.Event()
        self.prewarm_calls = 0
        self.prerendered: list[list[str]] = []
        self.close_calls: list[tuple] = []

    def prewarm(self) -> bool:
        self.prewarm_calls += 1
        self.entered.set()
        if self.prewarm_gate is not None:
            self.prewarm_gate.wait(timeout=3.0)
        return self.prewarm_ok

    def prerender(self, phrases) -> None:
        self.prerendered.append(list(phrases))

    def close(self, drain: bool = True, timeout: float = 0.0) -> None:
        self.close_calls.append((drain, timeout))


class SpeechEngineLoaderTests(unittest.TestCase):
    def _cfg(self):
        return esc.validate_config(json.loads(json.dumps(esc.DEFAULT_CONFIG)))

    def _wait(self, loader: esc.SpeechEngineLoader, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while not loader.poll() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(loader.poll(), "loader did not finish in time")

    def test_success_waits_for_prewarm_then_transfers_ready_engine(self) -> None:
        gate = threading.Event()
        engine = _Engine(prewarm_gate=gate)
        cfg = self._cfg()
        seen: list[tuple] = []
        logs: list[str] = []

        def make(cfg_, *, log=None):
            seen.append((cfg_, log))
            return engine

        loader = esc.SpeechEngineLoader(cfg, log=logs.append, phrases=["A", "B"],
                                        make_tts_fn=make)
        loader.start()
        self.assertTrue(engine.entered.wait(2.0))
        # While prewarm is blocked the loader is not done and exposes nothing.
        self.assertFalse(loader.poll())
        self.assertIsNone(loader.take_engine())
        gate.set()
        self._wait(loader)
        self.assertEqual(loader.error, "")
        self.assertIs(loader.take_engine(), engine)
        self.assertIsNone(loader.take_engine())  # ownership transferred once
        self.assertEqual(seen, [(cfg, logs.append)])
        self.assertEqual(engine.prewarm_calls, 1)
        self.assertEqual(engine.prerendered, [["A", "B"]])
        self.assertEqual(engine.close_calls, [])

    def test_prewarm_failure_closes_engine_and_reports_error(self) -> None:
        engine = _Engine(prewarm=False)
        loader = esc.SpeechEngineLoader(self._cfg(), phrases=["A"],
                                        make_tts_fn=lambda c, log=None: engine)
        loader.start()
        self._wait(loader)
        self.assertIsNone(loader.take_engine())
        self.assertIn("did not start", loader.error)
        self.assertEqual(len(engine.close_calls), 1)
        self.assertEqual(engine.prerendered, [])

    def test_make_tts_exception_is_reported_not_raised(self) -> None:
        def make(cfg_, *, log=None):
            raise RuntimeError("boom")

        loader = esc.SpeechEngineLoader(self._cfg(), make_tts_fn=make)
        loader.start()
        self._wait(loader)
        self.assertIsNone(loader.take_engine())
        self.assertEqual(loader.error, "boom")

    def test_cancel_while_prewarming_closes_engine_and_skips_prerender(self) -> None:
        gate = threading.Event()
        engine = _Engine(prewarm_gate=gate)
        loader = esc.SpeechEngineLoader(self._cfg(), phrases=["A"],
                                        make_tts_fn=lambda c, log=None: engine)
        loader.start()
        self.assertTrue(engine.entered.wait(2.0))
        releaser = threading.Timer(0.05, gate.set)
        releaser.start()
        try:
            t0 = time.monotonic()
            loader.cancel()
            elapsed = time.monotonic() - t0
        finally:
            gate.set()
            releaser.cancel()
        self.assertLess(elapsed, 1.2)            # joined once prewarm unblocked
        self.assertTrue(loader.poll())
        self.assertIsNone(loader.take_engine())
        self.assertGreaterEqual(len(engine.close_calls), 1)
        self.assertEqual(engine.prerendered, [])

    def test_cancel_after_ready_closes_ready_engine(self) -> None:
        engine = _Engine()
        loader = esc.SpeechEngineLoader(self._cfg(),
                                        make_tts_fn=lambda c, log=None: engine)
        loader.start()
        self._wait(loader)
        loader.cancel()
        self.assertIsNone(loader.take_engine())
        self.assertEqual(len(engine.close_calls), 1)

    def test_cancel_before_start_closes_late_engine(self) -> None:
        engine = _Engine()
        calls = []
        loader = esc.SpeechEngineLoader(
            self._cfg(), phrases=["A"],
            make_tts_fn=lambda c, log=None: (calls.append(1), engine)[1])
        loader.cancel()
        loader.start()
        self._wait(loader)
        self.assertEqual(calls, [1])
        self.assertIsNone(loader.take_engine())
        self.assertGreaterEqual(len(engine.close_calls), 1)
        self.assertEqual(engine.prerendered, [])

    def test_peek_engine_exposes_ready_engine_without_consuming_it(self) -> None:
        engine = _Engine()
        loader = esc.SpeechEngineLoader(self._cfg(), phrases=["A"],
                                        make_tts_fn=lambda c, log=None: engine)
        loader.start()
        self._wait(loader)
        self.assertIs(loader.peek_engine(), engine)
        self.assertIs(loader.peek_engine(), engine)      # still not consumed
        self.assertIs(loader.take_engine(), engine)
        self.assertIsNone(loader.peek_engine())
        self.assertIsNone(loader.take_engine())

    def test_cancel_interrupts_sapi_worker_startup_and_cleans_up(self) -> None:
        engine = esc.SapiTts(voice="", log=lambda _m: None)
        started = threading.Event()
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.wait.return_value = 0
        proc.stdin = mock.Mock()
        proc.stdout = mock.Mock()
        with mock.patch.object(engine, "_reader", side_effect=lambda _p: started.set()), \
                mock.patch.object(esc, "_powershell_exe", return_value="powershell.exe"), \
                mock.patch.object(esc.subprocess, "Popen", return_value=proc):
            loader = esc.SpeechEngineLoader(self._cfg(),
                                            make_tts_fn=lambda *a, **kw: engine)
            loader.start()
            try:
                self.assertTrue(started.wait(2.0), "SAPI worker never entered startup")
            finally:
                before = time.monotonic()
                loader.cancel()
                elapsed = time.monotonic() - before
            self.assertLess(elapsed, 2.0, f"Cancel waited {elapsed:.2f}s for the startup wait")
            self.assertTrue(loader.poll())
            self.assertIsNone(loader.peek_engine())
            self.assertIsNone(loader.take_engine())
            self.assertTrue(proc.wait.called)            # fake worker was quit/waited
            self.assertIsNone(engine._proc)
            self.assertTrue(engine._closed)


class TtsTempAndShutdownTests(unittest.TestCase):
    """Unique synthesis temp files and cancellable stalled synthesis."""

    def _stalled_piper(self, root: Path):
        """PiperTts with an isolated temp dir and a fake running worker."""
        with mock.patch.object(esc.tempfile, "gettempdir", return_value=str(root)):
            engine = esc.PiperTts(
                model_path=root / "fake.onnx", pylibs_dir=root,
                worker_script=root / "worker.py", log=lambda _m: None,
                cache_dir=root / "cache")
        accepted = threading.Event()
        proc = mock.Mock(stdout=None)
        proc.poll.return_value = None
        proc.wait.return_value = 0
        proc.stdin.flush.side_effect = accepted.set
        engine._proc = proc
        return engine, accepted

    def test_temp_wav_paths_unique_across_engines_and_requests(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            a = _BlockingTTS(td)
            b = _BlockingTTS(td)
            try:
                a_paths = [a._next_wav_path(), a._next_wav_path()]
                b_paths = [b._next_wav_path(), b._next_wav_path()]
                everything = a_paths + b_paths
                self.assertEqual(len(set(everything)), 4)
                self.assertTrue(all(p.suffix == ".wav" for p in everything))
                self.assertEqual(a_paths[0].parent, a._tmp_dir)
                self.assertEqual(b_paths[0].parent, b._tmp_dir)
                self.assertNotEqual(a_paths[0], b_paths[0])
            finally:
                a.close(drain=False)
                b.close(drain=False)

    def test_concurrent_cache_stores_use_distinct_part_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = _BlockingTTS(td)
            b = _BlockingTTS(td)
            try:
                phrase = "Shields 75 percent"
                self.assertEqual(a.cache_key(phrase), b.cache_key(phrase))
                src_a = root / "a.wav"
                src_b = root / "b.wav"
                src_a.write_bytes(b"A" * 120)
                src_b.write_bytes(b"B" * 120)
                barrier = threading.Barrier(2)
                lock = threading.Lock()
                parts: list[Path] = []
                real_copy = esc.shutil.copyfile

                def synchronized_copy(src, dst):
                    real_copy(src, dst)
                    with lock:
                        parts.append(Path(dst))
                    barrier.wait(timeout=3.0)

                results: list[Path | None] = [None, None]

                def store(index: int, src: Path) -> None:
                    results[index] = a._store_cache(phrase, src)

                # Both stores pause after writing their staging file, so a
                # shared .part path would collide when they try to replace.
                with mock.patch.object(esc.shutil, "copyfile",
                                       side_effect=synchronized_copy):
                    threads = [threading.Thread(target=store, args=(0, src_a)),
                               threading.Thread(target=store, args=(1, src_b))]
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        thread.join(timeout=5.0)
                self.assertTrue(all(not thread.is_alive() for thread in threads))
                expected = a.cache_path_for(phrase)
                self.assertEqual(results, [expected, expected])
                self.assertEqual(len(parts), 2)
                self.assertEqual(len(set(parts)), 2)
                self.assertTrue(all(p.name.endswith(".part") for p in parts))
                self.assertEqual(list((root / "cache").glob("*.part")), [])
                self.assertIn(expected.read_bytes(), (b"A" * 120, b"B" * 120))
            finally:
                a.close(drain=False)
                b.close(drain=False)

    def test_forced_close_cancels_stalled_synthesis_without_caching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            engine, accepted = self._stalled_piper(root)
            self.addCleanup(engine.close, drain=False)
            with mock.patch.object(esc.subprocess, "Popen",
                                   side_effect=AssertionError("Unexpected worker")):
                engine.prerender(["Shields 75 percent"])
                self.assertTrue(accepted.wait(2.0), "Fake worker got no request")
                closing = threading.Thread(target=engine.close,
                                           kwargs={"drain": False}, daemon=True)
                closing.start()
                try:
                    closing.join(timeout=2.0)
                    self.assertFalse(closing.is_alive(),
                                     "Forced close still waits for stalled synthesis")
                finally:
                    engine._done.set()       # late reply after cancellation
                    closing.join(timeout=5.0)
            self.assertIsNone(engine._proc)
            self.assertIsNone(engine.cached_path("Shields 75 percent"))
            self.assertEqual(list(engine._tmp_dir.glob("*")), [])
            self.assertFalse(engine.has_pending_speech())

    def test_forced_close_cancels_stalled_speech_synthesis_without_caching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            engine, accepted = self._stalled_piper(root)
            self.addCleanup(engine.close, drain=False)
            results: list[bool] = []
            speaker = threading.Thread(
                target=lambda: results.append(engine._speak_sync("Shields 75 percent")),
                daemon=True)
            with mock.patch.object(esc.subprocess, "Popen",
                                   side_effect=AssertionError("Unexpected worker")):
                speaker.start()
                self.assertTrue(accepted.wait(2.0), "Fake worker got no request")
                closing = threading.Thread(target=engine.close,
                                           kwargs={"drain": False}, daemon=True)
                closing.start()
                try:
                    closing.join(timeout=2.0)
                    self.assertFalse(closing.is_alive(),
                                     "Forced close still waits for stalled speech synthesis")
                finally:
                    engine._done.set()
                    closing.join(timeout=5.0)
                    speaker.join(timeout=5.0)
            self.assertEqual(results, [False])
            self.assertFalse(speaker.is_alive())
            self.assertIsNone(engine._proc)
            self.assertIsNone(engine.cached_path("Shields 75 percent"))
            self.assertEqual(list(engine._tmp_dir.glob("*")), [])

    def test_forced_close_cancels_stalled_sapi_synthesis(self) -> None:
        engine = esc.SapiTts(voice="", log=lambda _m: None, drop_stale=False)
        self.addCleanup(engine.close, drain=False)
        accepted = threading.Event()
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.wait.return_value = 0
        proc.stdout = mock.Mock()
        proc.stdin = mock.Mock()
        proc.stdin.flush.side_effect = accepted.set
        engine._proc = proc
        with mock.patch.object(engine, "_speak_oneshot",
                               side_effect=AssertionError("one-shot fallback during shutdown")):
            engine.speak("Shields 75 percent", category=esc.ANNOUNCE_CRITICAL_OFFLINE)
            self.assertTrue(accepted.wait(2.0), "Fake SAPI worker got no request")
            closing = threading.Thread(target=engine.close,
                                       kwargs={"drain": False}, daemon=True)
            closing.start()
            try:
                closing.join(timeout=2.0)
                self.assertFalse(closing.is_alive(),
                                 "Forced SAPI close still waits for stalled synthesis")
            finally:
                engine._done.set()
                closing.join(timeout=5.0)
        self.assertIsNone(engine._proc)
        self.assertTrue(engine._closed)
        self.assertFalse(engine.has_pending_speech())

    def test_drain_close_finishes_playing_and_queued_speech(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts = _BlockingTTS(td, drop_stale=False)
            try:
                tts.speak("blocker line", category=esc.ANNOUNCE_MANUAL)
                self.assertTrue(tts.started.wait(2.0))
                tts.speak("voice test", category=esc.ANNOUNCE_MANUAL)
                closing = threading.Thread(
                    target=lambda: tts.close(drain=True, timeout=5.0), daemon=True)
                closing.start()
                time.sleep(0.15)
                self.assertTrue(closing.is_alive(),
                                "Draining close cut off active/queued speech")
                tts.release.set()
                closing.join(timeout=5.0)
                self.assertFalse(closing.is_alive())
                self.assertEqual(tts.spoken, ["blocker line", "voice test"])
            finally:
                tts.release.set()
                tts.close(drain=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
