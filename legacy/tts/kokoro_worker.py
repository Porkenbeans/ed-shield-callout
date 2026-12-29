# ED Shield Callout Kokoro worker - Copyright (C) 2026 Porkenbeans
# SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
"""Persistent Kokoro TTS worker used by ed_shield_callout.py.

Loads the Kokoro ONNX model and voice embeddings once, then synthesizes one
WAV file per request. Protocol is identical to piper_worker.py:

  stdin : JSON {"id": <int>, "text": "<sentence>", "out": "<wav path>"}
          optionally with "voice": "<kokoro voice name>" and "lang": "<espeak lang>"
          to audition / switch voices without reloading the model
          or the line "__QUIT__" / EOF to exit
  stdout: "READY" / "DONE <id>" / "ERR <id> <message>" / "FAIL <message>"

Executed as a child process with ``tts/pylibs`` added to ``sys.path`` so the
project-local kokoro-onnx install is used.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import traceback
import wave
from pathlib import Path


def _out(line: str) -> None:
    try:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kokoro TTS synthesis worker")
    parser.add_argument("--model", required=True, help="path to kokoro-v1.0.onnx")
    parser.add_argument("--voices", required=True, help="path to voices-v1.0.bin")
    parser.add_argument("--pylibs", required=True, help="directory that contains kokoro_onnx")
    parser.add_argument("--voice", default="af_bella", help="Kokoro voice name, e.g. af_bella")
    parser.add_argument("--speed", type=float, default=1.0,
                        help="speaking speed (>1 faster, <1 slower)")
    parser.add_argument("--lang", default="en-us", help="language code for G2P, e.g. en-us / en-gb")
    parser.add_argument("--volume", type=float, default=1.0, help="output volume multiplier")
    args = parser.parse_args(argv)

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(levelname)s:%(name)s:%(message)s")
    sys.path.insert(0, str(Path(args.pylibs).resolve()))

    try:
        import numpy as np  # type: ignore
        from kokoro_onnx import Kokoro  # type: ignore
    except Exception as exc:  # noqa: BLE001 - startup failures must reach the parent
        _out(f"FAIL could not import kokoro_onnx: {exc}")
        return 1

    try:
        model_path = Path(args.model).resolve()
        voices_path = Path(args.voices).resolve()
        if not model_path.is_file():
            raise FileNotFoundError(f"Kokoro model not found: {model_path}")
        if not voices_path.is_file():
            raise FileNotFoundError(f"Kokoro voices file not found: {voices_path}")
        kokoro = Kokoro(str(model_path), str(voices_path))
        available = set(kokoro.get_voices())
        if args.voice not in available:
            raise ValueError(f"voice {args.voice!r} is not in {voices_path.name}")
    except Exception as exc:  # noqa: BLE001
        _out(f"FAIL could not load Kokoro: {exc}")
        return 1

    volume = max(0.0, min(2.0, float(args.volume)))
    speed = max(0.5, min(2.0, float(args.speed)))
    style_cache: dict[str, object] = {}
    _out("READY")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        if line == "__QUIT__":
            break
        req_id = -1
        try:
            req = json.loads(line)
            req_id = int(req.get("id", -1))
            text = str(req["text"])
            out_path = Path(req["out"])
            if not text.strip():
                _out(f"DONE {req_id}")
                continue
            voice_name = str(req.get("voice") or args.voice)
            lang = str(req.get("lang") or args.lang)
            style = style_cache.get(voice_name)
            if style is None:
                if voice_name not in available:
                    raise ValueError(f"voice {voice_name!r} is not in {voices_path.name}")
                style = kokoro.get_voice_style(voice_name)
                style_cache[voice_name] = style
            samples, sample_rate = kokoro.create(
                text, voice=style, speed=speed, lang=lang,
            )
            pcm = np.clip(np.asarray(samples, dtype=np.float32) * volume, -1.0, 1.0)
            pcm16 = (pcm * 32767.0).astype("<i2")
            tmp_path = out_path.with_name(out_path.name + ".part")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(tmp_path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(int(sample_rate))
                wav_file.writeframes(pcm16.tobytes())
            try:
                tmp_path.replace(out_path)
            except OSError:
                out_path = tmp_path
            _out(f"DONE {req_id}")
        except Exception as exc:  # noqa: BLE001 - report per-request failure, keep serving
            traceback.print_exc(file=sys.stderr)
            msg = " ".join(str(exc).split()) or exc.__class__.__name__
            _out(f"ERR {req_id} {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
