# ED Shield Callout Piper worker - Copyright (C) 2026 Porkenbeans
# SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
"""Persistent Piper TTS worker used by ed_shield_callout.py.

Loads the ONNX voice model once, then synthesizes one WAV file per request.

Protocol (UTF-8 lines):
  stdin : JSON {"id": <int>, "text": "<sentence>", "out": "<wav path>"}
          or the line "__QUIT__" / EOF to exit
  stdout: "READY"                        when the model is loaded
          "DONE <id>"                    when the WAV file is written
          "ERR <id> <message>"           when synthesis failed for that request
          "FAIL <message>"               when startup failed (process exits 1)

This file is executed as a child process with ``tts/pylibs`` added to
``sys.path`` so the project-local piper-tts install is used without touching
the system Python environment.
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
    parser = argparse.ArgumentParser(description="Piper TTS synthesis worker")
    parser.add_argument("--model", required=True, help="path to the .onnx voice model")
    parser.add_argument("--config", default="", help="path to the .onnx.json voice config")
    parser.add_argument("--pylibs", required=True, help="directory that contains piper_tts")
    parser.add_argument("--length-scale", type=float, default=1.0,
                        help="phoneme length scale (<1 faster, >1 slower)")
    parser.add_argument("--noise-scale", type=float, default=None,
                        help="generator noise (default: voice config value)")
    parser.add_argument("--noise-w-scale", type=float, default=None,
                        help="phoneme width noise (default: voice config value)")
    parser.add_argument("--volume", type=float, default=1.0, help="output volume multiplier")
    parser.add_argument("--sentence-silence", type=float, default=0.0,
                        help="seconds of silence between sentences")
    args = parser.parse_args(argv)

    # Keep stdout clean for the protocol: piper/onnxruntime log to stderr only.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(levelname)s:%(name)s:%(message)s")
    sys.path.insert(0, str(Path(args.pylibs).resolve()))

    try:
        from piper_tts import PiperVoice, SynthesisConfig  # type: ignore
    except Exception as exc:  # noqa: BLE001 - startup failures must reach the parent
        _out(f"FAIL could not import piper_tts: {exc}")
        return 1

    try:
        model_path = Path(args.model).resolve()
        config_path = Path(args.config).resolve() if args.config else None
        if not model_path.is_file():
            raise FileNotFoundError(f"voice model not found: {model_path}")
        if config_path is not None and not config_path.is_file():
            raise FileNotFoundError(f"voice config not found: {config_path}")
        voice = PiperVoice.load(model_path, config_path=config_path)
    except Exception as exc:  # noqa: BLE001
        _out(f"FAIL could not load voice: {exc}")
        return 1

    syn_config = SynthesisConfig(
        length_scale=args.length_scale,
        noise_scale=args.noise_scale,
        noise_w_scale=args.noise_w_scale,
        volume=args.volume,
        sentence_silence=args.sentence_silence,
    )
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
            tmp_path = out_path.with_name(out_path.name + ".part")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(tmp_path), "wb") as wav_file:
                voice.synthesize_wav(text, wav_file, syn_config=syn_config)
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
