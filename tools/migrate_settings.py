"""Explicitly import supported settings from a custom legacy install, once."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ship_monitor.migration import prepare_user_data
from ship_monitor.storage import data_directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-config", type=Path, required=True)
    parser.add_argument("--companion-settings", type=Path)
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    args = parser.parse_args()
    if not args.legacy_config.is_file():
        parser.error("The supplied legacy config does not exist")
    print(json.dumps(prepare_user_data(args.data_dir, legacy_config=args.legacy_config,
                                     companion_settings=args.companion_settings), indent=2))


if __name__ == "__main__":
    main()
