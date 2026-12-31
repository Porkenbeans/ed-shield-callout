"""Per-user successor settings, separate from the preserved legacy install."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, ClassVar


def data_directory() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
    return base / "EDShieldCallout"


class Settings:
    DEFAULTS: ClassVar[dict[str, Any]] = {
        "voice_enabled": False,
        "voice": "af_bella",
        "voice_assets": "",
        "always_on_top": False,
        "travel_effects": True,
        "shield_ripples": True,
        "shield_transitions": True,
        "journal_dir": "",
        "reader_overrides": {},
    }

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "settings.json"
        self.values = dict(self.DEFAULTS)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key, default in self.DEFAULTS.items():
                    if key in data and type(data[key]) is type(default):
                        self.values[key] = data[key]
        except (OSError, ValueError):
            pass

    def save(self, **changes: Any) -> None:
        for key, value in changes.items():
            if key not in self.DEFAULTS or type(value) is not type(self.DEFAULTS[key]):
                raise ValueError(f"Invalid setting: {key}")
        updated = {**self.values, **changes}
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix="settings-", suffix=".tmp", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(updated, stream, indent=2)
                stream.write("\n")
            os.replace(temp, self.path)
            self.values = updated
        finally:
            Path(temp).unlink(missing_ok=True)
