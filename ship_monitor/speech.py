"""Opt-in speech with read-only model access and an app-owned output cache."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from vendor import ed_shield_callout as engine

LOG = logging.getLogger(__name__)


def discover_assets(configured: str = "") -> Path | None:
    root = Path(__file__).resolve().parents[1]
    candidates = [Path(configured)] if configured else []
    candidates += [root / "tts", Path.home() / "Desktop" / "ED-Shield-Callout" / "tts", root.parent / "tts"]
    for path in candidates:
        if ((path / "kokoro" / "kokoro-v1.0.onnx").is_file()
                and (path / "kokoro" / "voices-v1.0.bin").is_file() and (path / "pylibs").is_dir()):
            return path.resolve()
    return None


class SpeechService:
    def __init__(self, directory: Path, *, assets: str = "", voice: str = "af_bella"):
        self.directory = directory
        self.assets = discover_assets(assets)
        self.voice = voice
        self._cv = threading.Condition(threading.RLock())
        self._enabled = False
        self._live = False
        self._closed = False
        self._engine = None
        self._loading = None
        self._status = "off"
        self._error = ""
        self._worker = threading.Thread(target=self._run, name="ship-voice", daemon=True)
        self._worker.start()

    def snapshot(self) -> dict:
        with self._cv:
            return {"enabled": self._enabled, "available": self.assets is not None,
                    "status": self._status, "error": self._error, "voice": self.voice}

    def set_enabled(self, enabled: bool) -> None:
        with self._cv:
            if enabled and self.assets is None:
                raise ValueError("Kokoro voice assets were not found. See the README for voice_assets.")
            self._enabled = enabled
            self._error = ""
            self._status = "starting" if enabled and self._engine is None else ("ready" if enabled else "off")
            if not enabled and self._engine is not None:
                self._engine.discard_pending_combat()
            self._cv.notify_all()

    def set_live(self, live: bool) -> None:
        with self._cv:
            if self._live and not live and self._engine is not None:
                self._engine.discard_pending_combat()
            self._live = live

    def discard_combat(self) -> None:
        with self._cv:
            if self._engine is not None:
                self._engine.discard_pending_combat()

    def speak(self, text: str, category: str, *, manual: bool = False) -> None:
        with self._cv:
            if self._enabled and self._engine is not None and (manual or self._live):
                self._engine.speak(text, category=category)

    def _run(self) -> None:
        current = None
        while True:
            with self._cv:
                self._cv.wait_for(lambda ready=current is not None: self._closed or self._enabled != ready)
                if self._closed:
                    break
                wanted = self._enabled
            if wanted:
                assert self.assets is not None
                candidate = engine.KokoroTts(
                    model_path=self.assets / "kokoro" / "kokoro-v1.0.onnx",
                    voices_path=self.assets / "kokoro" / "voices-v1.0.bin",
                    pylibs_dir=self.assets / "pylibs",
                    worker_script=Path(__file__).resolve().parents[1] / "vendor" / "kokoro_worker.py",
                    voice=self.voice, cache_dir=self.directory / "voice-cache", log=LOG.warning,
                    startup_timeout_s=30.0,
                )
                # The original engine supports a separate cache. Its temporary WAV
                # output is also redirected, so no output is shared with the overlay.
                candidate._tmp_dir = self.directory / "voice-temp"
                candidate._tmp_dir.mkdir(parents=True, exist_ok=True)
                with self._cv:
                    self._loading = candidate
                try:
                    ready = candidate.prewarm()
                except Exception:
                    LOG.exception("Voice startup failed")
                    ready = False
                with self._cv:
                    self._loading = None
                    keep = ready and self._enabled and not self._closed
                    if keep:
                        current = candidate
                        self._engine = candidate
                        self._status = "ready"
                    elif not ready and self._enabled:
                        self._enabled = False
                        self._status = "error"
                        self._error = "Voice could not start; see this app's log."
                if not keep:
                    candidate.close(drain=False, timeout=1.0)
            elif current is not None:
                with self._cv:
                    self._engine = None
                current.close(drain=False, timeout=2.0)
                current = None
        if current is not None:
            current.close(drain=False, timeout=2.0)

    def close(self) -> None:
        with self._cv:
            self._closed = True
            current = self._engine
            loading = self._loading
            self._engine = None
            self._cv.notify_all()
        if current is not None:
            current.close(drain=False, timeout=1.0)
        if loading is not None:
            loading.close(drain=False, timeout=1.0)
        self._worker.join(timeout=2.0)
