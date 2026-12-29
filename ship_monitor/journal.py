"""Read official game metadata. No model, attitude or damage data is invented."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

SHIP_NAMES = {
    "anaconda": "Anaconda", "asp": "Asp Explorer", "asp_scout": "Asp Scout",
    "adder": "Adder", "belugaliner": "Beluga Liner", "cobramkiii": "Cobra Mk III",
    "cobramkiv": "Cobra Mk IV", "cobramkv": "Cobra Mk V", "corsair": "Corsair",
    "cutter": "Imperial Cutter", "diamondback": "Diamondback Scout",
    "diamondbackxl": "Diamondback Explorer", "dolphin": "Dolphin", "eagle": "Eagle",
    "empire_courier": "Imperial Courier", "empire_eagle": "Imperial Eagle",
    "empire_trader": "Imperial Clipper", "federation_corvette": "Federal Corvette",
    "federation_dropship": "Federal Dropship", "federation_dropship_mkii": "Federal Assault Ship",
    "federation_gunship": "Federal Gunship", "ferdelance": "Fer-de-Lance",
    "hauler": "Hauler", "independant_trader": "Keelback", "krait_mkii": "Krait Mk II",
    "krait_light": "Krait Phantom", "mamba": "Mamba", "orca": "Orca",
    "panthermkii": "Panther Clipper Mk II", "python": "Python", "python_nx": "Python Mk II",
    "sidewinder": "Sidewinder", "type6": "Type-6 Transporter", "type7": "Type-7 Transporter",
    "type8": "Type-8 Transporter", "type9": "Type-9 Heavy", "type9_military": "Type-10 Defender",
    "viper": "Viper Mk III", "viper_mkiv": "Viper Mk IV", "vulture": "Vulture",
    "mandalay": "Mandalay",
}


def finite(value: Any, minimum: float = 0.0) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) and number >= minimum else None


def ship_label(code: str) -> str:
    return SHIP_NAMES.get(code.lower(), re.sub(r"[_-]+", " ", code).title())


def event_timestamp(event: dict[str, Any]) -> float | None:
    value = event.get("timestamp")
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.timestamp() if parsed.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


class ShipMetadata:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {
            "code": "", "name": "Your vessel", "type": "Awaiting ship identity", "ident": "—",
            "system": "Unknown system", "location": "Awaiting journal", "fuel_capacity": None,
        }
        self.code = ""
        self.session_started: float | None = None

    def apply(self, event: dict[str, Any]) -> None:
        kind = event.get("event")
        if kind == "LoadGame":
            self.session_started = event_timestamp(event) or self.session_started
        if kind in {"LoadGame", "Loadout", "ShipyardSwap", "SetUserShipName"}:
            code = event.get("Ship") or event.get("ShipType")
            code = code.strip().lower()[:100] if isinstance(code, str) else ""
            if code:
                if code != self.code:
                    self.data.update(name="Your vessel", ident="—", fuel_capacity=None)
                self.code = code
                self.data["code"] = code
                self.data["type"] = str(event.get("Ship_Localised") or event.get("ShipType_Localised") or ship_label(code))[:120]
            if isinstance(event.get("ShipName"), str) and event["ShipName"]:
                self.data["name"] = event["ShipName"][:120]
            if isinstance(event.get("ShipIdent"), str) and event["ShipIdent"]:
                self.data["ident"] = event["ShipIdent"][:40]
            capacity = event.get("FuelCapacity")
            if isinstance(capacity, dict):
                capacity = capacity.get("Main")
            capacity = finite(capacity)
            if capacity is not None:
                self.data["fuel_capacity"] = capacity
        if isinstance(event.get("StarSystem"), str):
            self.data["system"] = event["StarSystem"][:120]
        if kind in {"Location", "Docked"}:
            self.data["location"] = str(event.get("StationName") or "Normal space")[:120]
        elif kind in {"Undocked", "SupercruiseExit"}:
            self.data["location"] = "Normal space"
        elif kind in {"FSDJump", "SupercruiseEntry", "CarrierJump"}:
            self.data["location"] = "Supercruise" if kind != "CarrierJump" else "Carrier arrival"

    def seed(self, journal_dir: Path) -> None:
        """Recover metadata when launched after Loadout, with a bounded read."""
        paths = sorted(journal_dir.glob("Journal.*.log"), key=lambda p: p.name)[-3:]
        for path in paths:
            try:
                with path.open("rb") as stream:
                    size = stream.seek(0, 2)
                    start = max(0, size - 4 * 1024 * 1024)
                    stream.seek(start)
                    if start:
                        stream.readline()
                    for line in stream:
                        try:
                            event = json.loads(line)
                            if isinstance(event, dict):
                                self.apply(event)
                        except (ValueError, UnicodeDecodeError):
                            continue
            except OSError:
                continue


def status_details(status: dict[str, Any] | None, age: float, *, observed: bool = False) -> dict[str, Any]:
    empty = {"fuel_main": None, "fuel_reservoir": None, "pips": None, "flags": None}
    if not status or (not observed and (not math.isfinite(age) or not 0 <= age <= 5.0)):
        return empty
    fuel = status.get("Fuel")
    fuel = fuel if isinstance(fuel, dict) else {}
    flags = status.get("Flags")
    flags = flags if isinstance(flags, int) and not isinstance(flags, bool) else None
    pips = status.get("Pips")
    if (not isinstance(pips, list) or len(pips) != 3
            or any(finite(n) is None or float(n) > 8 for n in pips)):
        pips = None
    else:
        pips = [float(n) / 2.0 for n in pips]
    return {
        "fuel_main": finite(fuel.get("FuelMain")),
        "fuel_reservoir": finite(fuel.get("FuelReservoir")),
        "pips": pips,
        "flags": None if flags is None else {
            "docked": bool(flags & 1), "landed": bool(flags & 2),
            "gear": bool(flags & 4), "supercruise": bool(flags & 16),
            "hardpoints": bool(flags & 64), "cargo_scoop": bool(flags & 512),
            "overheating": bool(flags & 1048576), "danger": bool(flags & 4194304),
        },
    }
