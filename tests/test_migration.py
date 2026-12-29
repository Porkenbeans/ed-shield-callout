from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from ship_monitor.migration import prepare_user_data
from ship_monitor.storage import Settings
from ship_monitor.telemetry import reader_config


def test_migration_preserves_custom_thresholds_and_prefers_prototype_voice_settings(tmp_path):
    legacy=tmp_path/"config.json"
    legacy.write_text(json.dumps({"thresholds":[85,50,10],"phrase":"Shield {pct}","confirm_samples":3,
        "tts":{"enabled":False,"voice":"af_heart"},"hud":{"x":1234}}),encoding="utf-8")
    prototype=tmp_path/"prototype.json"
    prototype.write_text(json.dumps({"voice_enabled":True,"voice":"af_bella","travel_effects":False,
                                    "voice_assets":"old-install/tts"}),encoding="utf-8")
    before=legacy.read_bytes(),prototype.read_bytes()
    result=prepare_user_data(tmp_path/"data",legacy_config=legacy,companion_settings=prototype)
    values=Settings(tmp_path/"data").values
    assert result["imported"] and result["custom_reader_settings"]
    assert values["voice_enabled"] and values["voice"]=="af_bella"
    assert values["voice_assets"]=="" and not values["travel_effects"]
    config=reader_config(overrides=values["reader_overrides"])
    assert config.thresholds==(85,50,10) and config.confirm_samples==3
    assert not config.hud_enabled and not config.tts_enabled
    assert (legacy.read_bytes(),prototype.read_bytes())==before
    assert (tmp_path/"data/migration-backup/legacy-config.json").read_bytes()==before[0]


def test_existing_successor_settings_are_never_overwritten(tmp_path):
    settings=Settings(tmp_path)
    settings.save(voice_enabled=False,always_on_top=True)
    before=settings.path.read_bytes()
    assert prepare_user_data(tmp_path)["imported"] is False
    assert settings.path.read_bytes()==before


def test_fresh_install_enables_callouts_but_bad_old_config_is_not_partially_imported(tmp_path):
    bad=tmp_path/"config.json"
    bad.write_text('{"thresholds":"broken","tts":{"enabled":true}}',encoding="utf-8")
    result=prepare_user_data(tmp_path/"data",legacy_config=bad)
    values=Settings(tmp_path/"data").values
    assert values["voice_enabled"] and not values["reader_overrides"]
    assert result["warning"] and (tmp_path/"data/migration-backup/legacy-config.json").exists()
