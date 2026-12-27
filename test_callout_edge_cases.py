"""Additional offline checks for the local 1.5.5 patch.

Place next to ed_shield_callout.py and run
    python -B -m unittest -v test_callout_edge_cases

The tests use temporary journals, simulated speech output and a fake subprocess.
They require no models, audio playback, Windows UI or game session.
"""
import os
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
