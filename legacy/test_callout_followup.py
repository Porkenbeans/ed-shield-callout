"""Additional offline checks for ED Shield Callout, originally run against 8ffcd55.

On Windows, put this file alongside test_stability_1_5_5.py and run
    python -B -m unittest -v test_callout_followup

The tests express expected behavior. Failures identify gaps in v1.5.5.
They reuse the project's simulated live loop. No game or audio is required.
"""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

import ed_shield_callout as app
import test_stability_1_5_5 as sim


LOW_SHIELD = app.DEFAULT_PHRASES["10"]


class HeadlessHud(app.HudOverlay):
    """Keep the application's actual toast and indicator logic without a window."""

    def __init__(self, harness, cfg, **kwargs):
        super().__init__(cfg, **kwargs)

    def start(self):
        return True


class HeldSpeech(sim._BlockingTTS):
    """Use the real queue, with audio replaced by the project's blocking fake."""

    def __init__(self, harness):
        super().__init__(harness.dir, drop_stale=harness.cfg.tts_drop_stale)
        self.first = not harness.tts_instances
        if not self.first:
            self.release.set()

    def prewarm(self):
        if self.first:
            self.speak("Previous line", category=app.ANNOUNCE_MANUAL)
            return self.started.wait(2)
        return True

    def prerender(self, phrases):
        pass


@unittest.skipUnless(os.name == "nt", "The project live harness exits via the Windows tray.")
class FollowupLiveTests(unittest.TestCase):
    def run_held(self, h):
        def factory(*args, **kwargs):
            engine = HeldSpeech(h)
            self.addCleanup(engine.release.set)
            return engine

        with mock.patch.object(sim, "FakeTTS", factory), mock.patch.object(sim, "FakeHud", HeadlessHud):
            self.assertEqual(h.run(), 0)
        return [line for engine in h.tts_instances for line in engine.spoken]

    def after_collapse(self, *, swap=False, hull=1.0):
        def script(h, i, now):
            if i == 0:
                return h.sample(1.0)
            if i == 5:  # Let the busy speaker proceed after the new ship has been seen.
                h.tts_instances[0].release.set()
            if swap and i >= 3:
                return h.sample(1.0, entity=0xBBBB)
            return h.sample(0.0, hull=hull)

        h = sim.LiveHarness(self, script, quit_at=1000.75)
        spoken = self.run_held(h)
        self.assertIn(LOW_SHIELD, [a[0] for a in h.console.announcements])
        return h.hud._snapshot(), spoken

    def test_same_ship_retains_offline_and_critical_hull_speech(self):
        snap, spoken = self.after_collapse(hull=0.49)
        self.assertEqual(snap.toast_text, app.DEFAULT_HULL_PHRASE.format(pct="50"))
        self.assertEqual(spoken, ["Previous line",
                                  app.DEFAULT_HULL_PHRASE.format(pct="50"),
                                  LOW_SHIELD])

    def test_ship_change_clears_previous_toast(self):
        snap, _ = self.after_collapse(swap=True)
        self.assertEqual(snap.ratio, 1.0)
        self.assertEqual(snap.toast_text, "")

    def test_ship_change_discards_previous_queued_combat_speech(self):
        _, spoken = self.after_collapse(swap=True)
        self.assertNotIn(LOW_SHIELD, spoken)

    def test_offline_toast_preserves_independent_hull_highlight(self):
        snap, _ = self.after_collapse(hull=0.49)
        self.assertEqual(snap.toast_text, app.DEFAULT_HULL_PHRASE.format(pct="50"))
        self.assertEqual(snap.hull_hot, 50.0)

    def test_tray_tracks_valid_readings_with_console_status_disabled(self):
        def script(h, i, now):
            return h.sample(1.0 if i == 0 else 0.25)

        h = sim.LiveHarness(self, script, quit_at=1030.0)
        h.clock.yield_s = 0
        h.cfg = replace(h.cfg, status_line=False)
        self.assertEqual(h.run(), 0)
        self.assertEqual(h.hud.updates[-1][1], 0.25)
        self.assertIn("25.0%", h.tray.statuses[-1][1])

    def test_two_readings_separated_by_a_stall_do_not_confirm(self):
        def script(h, i, now):
            if i == 2:
                h.clock.now += 2.0  # No poll returned None while the loop was blocked.
            return h.sample(0.74 if i in (1, 2) else 1.0)

        h = sim.LiveHarness(self, script, quit_at=1003.0)
        self.assertEqual(h.run(), 0)
        self.assertEqual(h.console.announcements, [])

    def test_missed_poll_breaks_confirmation_without_hiding_live_hud(self):
        def script(h, i, now):
            if i == 2:
                return None
            return h.sample(1.0 if i == 0 else 0.49, hull=1.0 if i == 0 else 0.49)

        h = sim.LiveHarness(self, script, quit_at=1000.5)
        self.assertEqual(h.run(), 0)
        self.assertEqual([(a[0], a[3]) for a in h.console.announcements], [
            ("Shields are at 50 percent", h.poll_counts[4]),
            ("Hull is at 50 percent", h.poll_counts[4]),
        ])
        self.assertEqual(h.hud.searching_times, [])

    def test_missing_hull_breaks_only_hull_confirmation(self):
        def script(h, i, now):
            if i == 0:
                return h.sample(1.0)
            return h.sample(0.49, hull=0.49 if i == 1 or i >= 42 else None)

        h = sim.LiveHarness(self, script, quit_at=1002.5)
        self.assertEqual(h.run(), 0)
        self.assertEqual([(a[0], a[3]) for a in h.console.announcements], [
            ("Shields are at 50 percent", h.poll_counts[2]),
            ("Hull is at 50 percent", h.poll_counts[43]),
        ])
        self.assertEqual(h.hud.searching_times, [])

    def test_switching_voices_preserves_current_ship_critical_speech(self):
        def picker(h, proc):
            if proc.returncode is None:
                h.set_saved_voice("bf_emma")
                proc.returncode = 0

        def script(h, i, now):
            if i == 40:
                h.tts_instances[0].release.set()
            return h.sample(1.0 if i == 0 else 0.0)

        h = sim.LiveHarness(self, script, quit_at=1006.0, on_picker_poll=picker)
        default_actions = h.tray_actions
        h.tray_actions = lambda ctx: "voice" if ctx.ticks == 6 else default_actions(ctx)
        spoken = self.run_held(h)
        self.assertEqual(len(h.tts_instances), 2)
        self.assertIn(LOW_SHIELD, [a[0] for a in h.console.announcements])
        self.assertEqual(spoken.count(LOW_SHIELD), 1, spoken)


class FollowupLifecycleTests(unittest.TestCase):
    def test_rotation_reads_the_old_tail_before_the_new_header_once(self):
        with tempfile.TemporaryDirectory() as root:
            old = Path(root) / "Journal.001.log"
            new = Path(root) / "Journal.002.log"
            old.write_bytes(b'{"event":"Startup"}\n')
            watcher = app.StatusWatcher(Path(root))
            clock = sim.FakeClock()
            with mock.patch.object(app, "time", clock):
                self.assertEqual(watcher.poll_journal(), [])
                with old.open("ab") as stream:
                    stream.write(b'{"event":"ShipyardSwap"}\n')
                new.write_bytes(b'{"event":"Fileheader"}\n')
                os.utime(old, (1700000000, 1700000000))
                os.utime(new, (1700000010, 1700000010))
                clock.now += 0.6
                events = watcher.poll_journal()
                clock.now += 0.6
                events.extend(watcher.poll_journal())
            self.assertEqual([e["event"] for e in events], ["ShipyardSwap", "Fileheader"])

    def test_cancel_can_interrupt_a_voice_worker_that_never_becomes_ready(self):
        cfg = app.validate_config(app.DEFAULT_CONFIG)
        engine = app.make_tts(cfg)
        # Exercise the real prewarm/close locking, but bound a failure to 3 s.
        # Kokoro normally waits up to 90 s. The fake process exits instantly on quit.
        engine._startup_timeout_s = 3.0
        started = threading.Event()
        proc = mock.Mock(stdin=None, stdout=None)
        proc.poll.return_value = None
        proc.wait.return_value = 0
        with mock.patch.object(engine, "_validate_assets", return_value=None), \
                mock.patch.object(engine, "_reader", side_effect=lambda p: started.set()), \
                mock.patch.object(app.subprocess, "Popen", return_value=proc):
            loader = app.SpeechEngineLoader(cfg, make_tts_fn=lambda *a, **kw: engine)
            loader.start()
            try:
                self.assertTrue(started.wait(2), "Mock worker never entered startup")
            finally:
                before = time.monotonic()
                loader.cancel()
                elapsed = time.monotonic() - before
            self.assertLess(elapsed, 2.0, f"Cancel waited {elapsed:.2f}s for startup timeout")
            self.assertTrue(loader.poll())
            self.assertIsNone(loader.take_engine())


if __name__ == "__main__":
    unittest.main(verbosity=2)
