"""Offline regressions for journal, speech and config edge cases.

Place next to ed_shield_callout.py and run
    python -B -m unittest -v test_callout_edge_cases

The tests use temporary journals, simulated speech output and a fake subprocess.
They require no models, audio playback, Windows UI or game session.
"""
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import ed_shield_callout as app


class CalloutEdgeCases(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = app.validate_config(app.DEFAULT_CONFIG)

    def engine(self, voice):
        with mock.patch.object(app.tempfile, "gettempdir", return_value=str(self.root)):
            engine = app.make_tts(self.cfg, voice=voice, cache_dir=self.root / "cache")
        self.addCleanup(engine.close, drain=False)
        return engine

    def test_missing_active_journal_does_not_replay_archived_session(self):
        archived = self.root / "Journal.001.log"
        active = self.root / "Journal.002.log"
        archived.write_bytes(b'{"event":"Died"}\n{"event":"Loadout"}\n')
        active.write_bytes(b'{"event":"Fileheader"}\n')
        os.utime(archived, (1700000000, 1700000000))
        os.utime(active, (1700000010, 1700000010))
        watcher = app.StatusWatcher(self.root)
        self.assertEqual(watcher.poll_journal(), [])
        active.unlink()
        self.assertEqual(watcher.poll_journal(), [], "Replayed events from an older session")

    def test_journal_session_and_part_order_ignores_copied_archive_mtime(self):
        archive = self.root / "Journal.261226190000.01.log"
        active = self.root / "Journal.2026-12-27T190000.99.log"
        archive.write_bytes(b'{"event":"Died"}\n')
        active.write_bytes(b'{"event":"Fileheader"}\n')
        os.utime(active, (1700000010, 1700000010))
        os.utime(archive, (1700000030, 1700000030))
        watcher = app.StatusWatcher(self.root)
        self.assertEqual(watcher.poll_journal(), [])
        with active.open("ab") as stream:
            stream.write(b'{"event":"ShipyardSwap"}\n')
        self.assertEqual(watcher.poll_journal(), [{"event": "ShipyardSwap"}])

        with active.open("ab") as stream:
            stream.write(b'{"event":"ShieldState"}\n')
        next_part = self.root / "Journal.2026-12-27T190000.100.log"
        next_part.write_bytes(b'{"event":"Fileheader"}\n{"event":"Loadout"}\n')
        os.utime(next_part, (1700000000, 1700000000))
        watcher._journal_next_scan = 0.0
        self.assertEqual([ev["event"] for ev in watcher.poll_journal()],
                         ["ShieldState", "Fileheader", "Loadout"])
        self.assertEqual(watcher.poll_journal(), [])

    def test_cached_critical_alert_bypasses_active_prerender_and_uncached_warning(self):
        engine = self.engine("af_bella")
        critical = "Hull is at 10 percent"
        routine = "Shields are at 80 percent"
        cached = engine.cache_path_for(critical)
        cached.parent.mkdir()
        cached.write_bytes(critical.encode() * 5)
        rendering, finish_render, critical_played = (threading.Event() for _ in range(3))
        played = []

        def synthesize(text, path):
            if text == "Background phrase":
                rendering.set()
                if not finish_render.wait(5.0):
                    return False
            path.write_bytes(text.encode() * 5)
            return True

        def play(path):
            played.append(path.read_bytes())
            if path == cached:
                critical_played.set()
            return True

        with mock.patch.object(engine, "_synthesize", side_effect=synthesize), \
                mock.patch.object(engine, "_play", side_effect=play):
            try:
                engine.prerender(["Background phrase"])
                self.assertTrue(rendering.wait(2.0))
                engine.speak(routine, category=app.ANNOUNCE_SHIELD_WARNING)
                engine.speak(critical, category=app.ANNOUNCE_CRITICAL_HULL)
                self.assertTrue(critical_played.wait(2.0), "Cached critical warning waited for synthesis")
                self.assertEqual(played, [critical.encode() * 5])
                finish_render.set()
                self.assertTrue(engine.wait_drained(timeout=2.0))
                self.assertEqual(played, [critical.encode() * 5, routine.encode() * 5])
            finally:
                finish_render.set()
                engine.close(drain=False)

    def test_ship_change_cancels_combat_line_still_synthesizing(self):
        engine = self.engine("af_bella")
        engine.drop_stale = False
        old = "Hull is at 10 percent"
        ready, finish = threading.Event(), threading.Event()
        played = []

        def synthesize(text, path):
            if text == old:
                ready.set()
                if not finish.wait(5.0):
                    return False
            path.write_bytes(text.encode() * 8)
            return True

        def play(path):
            played.append(path.read_bytes())
            return True

        with mock.patch.object(engine, "_synthesize", side_effect=synthesize), \
                mock.patch.object(engine, "_play", side_effect=play):
            try:
                engine.speak(old, category=app.ANNOUNCE_CRITICAL_HULL)
                self.assertTrue(ready.wait(2.0))
                engine.speak("Test voice")
                self.assertEqual(engine.discard_pending_combat(), 1)
                engine.speak("Current ship warning", category=app.ANNOUNCE_SHIELD_WARNING)
                finish.set()
                self.assertTrue(engine.wait_drained(timeout=2.0))
                self.assertEqual(played, [b"Test voice" * 8, b"Current ship warning" * 8])
            finally:
                finish.set()
                engine.close(drain=False)

    def test_sapi_discards_old_combat_before_dispatching_to_worker(self):
        engine = app.SapiTts()
        waiting, ready = threading.Event(), threading.Event()
        proc = mock.Mock(stdout=None)
        proc.poll.return_value = None
        proc.wait.return_value = 0
        proc.stdin.flush.side_effect = engine._done.set

        def start_worker():
            waiting.set()
            if not ready.wait(5.0):
                return False
            engine._proc = proc
            return True

        with mock.patch.object(engine, "_ensure_proc_locked", side_effect=start_worker), \
                mock.patch.object(engine, "_speak_oneshot") as fallback:
            try:
                engine.speak("Old ship warning", category=app.ANNOUNCE_CRITICAL_HULL)
                self.assertTrue(waiting.wait(2.0))
                engine.speak("Test voice")
                self.assertEqual(engine.discard_pending_combat(), 1)
                ready.set()
                self.assertTrue(engine.wait_drained(timeout=2.0))
                proc.stdin.write.assert_called_once_with("Test voice\n")
                fallback.assert_not_called()
            finally:
                ready.set()
                engine.close(drain=False)

    def test_voice_and_hud_saves_in_separate_processes_keep_both_edits(self):
        path = self.root / "config.json"
        original = (b'{\r\n  "hud": {"position": "anchor", "x": 0, "y": 0},\r\n'
                    b'  "tts": {"voice": "af_bella", "engine": "kokoro"},\r\n'
                    b'  "extra": {"keep": true}\r\n}\r\n')
        path.write_bytes(original)
        picker = """
from pathlib import Path
import sys
import ed_shield_callout as app

sleep = app.time.sleep
def notify_wait(delay):
    print('waiting', flush=True)
    app.time.sleep = sleep
    sleep(delay)

app.time.sleep = notify_wait
app.save_voice_to_config(Path(sys.argv[1]), 'bf_emma', 'kokoro')
print('saved', flush=True)
"""
        child = None
        replace = os.replace

        def overlap_voice_save(src, dst):
            nonlocal child
            child = subprocess.Popen([sys.executable, "-B", "-c", picker, str(path)],
                                     cwd=app.SCRIPT_DIR, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True)
            first_line = Queue()
            reader = threading.Thread(target=lambda: first_line.put(child.stdout.readline()), daemon=True)
            reader.start()
            try:
                # The child has either hit the live writer's lock or already
                # overwritten the old config. Finish the HUD write at this point.
                self.assertIn(first_line.get(timeout=5.0).strip(), ("waiting", "saved"))
                reader.join(timeout=2.0)
                replace(src, dst)
            finally:
                if reader.is_alive():
                    child.kill()
                    reader.join(timeout=2.0)

        try:
            with mock.patch.object(app.os, "replace", side_effect=overlap_voice_save):
                app.save_hud_position_to_config(path, position="free", x=123, y=-456)
            output, _ = child.communicate(timeout=5.0)
            self.assertEqual(child.returncode, 0, output)
        finally:
            if child is not None:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5.0)
                child.stdout.close()
        self.assertEqual(path.read_bytes(), original.replace(b'"anchor"', b'"free"')
                         .replace(b'"x": 0', b'"x": 123').replace(b'"y": 0', b'"y": -456')
                         .replace(b'"af_bella"', b'"bf_emma"'))
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_old_voice_output_survives_new_voice_prerender(self):
        old = self.engine("af_bella")
        new = self.engine("bf_emma")
        old_line = app.DEFAULT_PHRASES["10"]
        new_line = app.DEFAULT_PHRASES["90"]
        old_bytes = b"old voice" * 12
        new_bytes = b"new voice" * 12
        played = []

        def synth_new(text, path):
            path.write_bytes(new_bytes)
            return True

        def synth_old(text, path):
            path.write_bytes(old_bytes)
            # Deterministic overlap. The new worker finishes its first file
            # after the old worker writes but before the old engine caches it.
            new._prerender_one(new_line)
            return True

        def play(path):
            played.append(path.read_bytes() if path.is_file() else None)
            return played[-1] is not None

        with mock.patch.object(old, "_synthesize", side_effect=synth_old), \
                mock.patch.object(new, "_synthesize", side_effect=synth_new), \
                mock.patch.object(old, "_play", side_effect=play):
            old._speak_sync(old_line)
        self.assertEqual(played, [old_bytes], "The original callout was lost or overwritten")
        self.assertEqual(new.cache_path_for(new_line).read_bytes(), new_bytes)

    def test_forced_close_interrupts_stalled_prerender_after_startup(self):
        engine = self.engine("af_bella")
        accepted = threading.Event()
        proc = mock.Mock(stdout=None)
        proc.poll.return_value = None
        proc.wait.return_value = 0
        proc.stdin.flush.side_effect = accepted.set
        engine._proc = proc  # Worker is already running and accepts requests.
        with mock.patch.object(app.subprocess, "Popen", side_effect=AssertionError("Unexpected worker")):
            engine.prerender(["Shields are at 90 percent"])
            self.assertTrue(accepted.wait(2), "Mock did not receive a request")
            closing = threading.Thread(target=engine.close, kwargs={"drain": False}, daemon=True)
            closing.start()
            try:
                closing.join(timeout=2.0)
                self.assertFalse(closing.is_alive(), "Close still waits for background synthesis")
            finally:
                # Simulate a late reply to avoid the full synthesis timeout on failures.
                engine._done.set()
                closing.join(timeout=5.0)
        self.assertIsNone(engine._proc)

    def test_forced_close_cleans_up_wav_written_by_exiting_worker(self):
        engine = self.engine("af_bella")
        accepted = threading.Event()
        proc = mock.Mock(stdout=None)
        proc.poll.return_value = None
        proc.stdin.flush.side_effect = accepted.set

        def finish_on_exit(timeout):
            payload = proc.stdin.write.call_args_list[0].args[0]
            Path(json.loads(payload)["out"]).write_bytes(b"late WAV output" * 5)
            return 0

        proc.wait.side_effect = finish_on_exit
        engine._proc = proc
        phrase = "Shields are at 50 percent"
        engine.prerender([phrase])
        self.assertTrue(accepted.wait(2.0))
        engine.close(drain=False)
        self.assertIsNone(engine.cached_path(phrase))
        self.assertEqual(list(engine._tmp_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
