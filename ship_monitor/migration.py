"""One-time, read-only import from legacy Callout and the Ship Monitor prototype."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .storage import Settings
from .telemetry import engine, reader_config


def read_object(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def prepare_user_data(directory: Path, *, legacy_config: Path | None = None,
                      companion_settings: Path | None = None) -> dict:
    """Do not modify either source or overwrite an existing v2 settings file.

    This is called automatically only for the normal per-user data folder, not
    for explicit isolated test/demo directories. No personal data is packaged.
    """
    settings = Settings(directory)
    if settings.path.exists():
        return {"imported": False, "reason": "Existing successor settings preserved"}
    directory.mkdir(parents=True, exist_ok=True)
    legacy, companion = read_object(legacy_config), read_object(companion_settings)
    # Save exact originals alongside the new settings for rollback and unsupported
    # options. The copies stay in the user's data folder, never the repository.
    for source, name in [(legacy_config, "legacy-config.json"), (companion_settings, "ship-monitor-settings.json")]:
        destination = directory / "migration-backup" / name
        if source is not None and source.is_file() and not destination.exists():
            destination.parent.mkdir(exist_ok=True)
            shutil.copy2(source, destination)
    values = {"voice_enabled": True}
    tts = legacy.get("tts", {})
    if isinstance(tts, dict):
        if type(tts.get("enabled")) is bool:
            values["voice_enabled"] = tts["enabled"]
        if tts.get("engine", "kokoro") == "kokoro" and isinstance(tts.get("voice"), str):
            values["voice"] = tts["voice"]
    if isinstance(legacy.get("journal_dir"), str):
        values["journal_dir"] = legacy["journal_dir"]
    allowed = set(engine.DEFAULT_CONFIG) - {"tts", "hud", "display", "log_file", "journal_dir"}
    overrides = {key: value for key, value in legacy.items() if key in allowed}
    # Validate as a unit: never import partial, guessed threshold configuration.
    warning = ""
    try:
        reader_config(values.get("journal_dir", ""), overrides)
    except (ValueError, TypeError, KeyError):
        overrides = {}
        warning = "Legacy reader settings were invalid; defaults used. Original config is backed up."
    values["reader_overrides"] = overrides
    for key, default in Settings.DEFAULTS.items():
        if key != "reader_overrides" and key in companion and type(companion[key]) is type(default):
            values[key] = companion[key]
    # Prefer the release's bundled voice models, not a path back into the old app.
    values["voice_assets"] = ""
    settings.save(**values)
    report = {"imported": True, "legacy_found": bool(legacy), "prototype_found": bool(companion),
              "custom_reader_settings": bool(overrides), "warning": warning,
              "legacy_only_features": "HUD/tray, Piper and interactive voice picker remain in the legacy app"}
    (directory / "migration.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
