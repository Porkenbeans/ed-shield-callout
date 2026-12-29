"""Build an allow-listed distributable; never package personal data or a venv.

UI libraries must already have been installed into ./lib with pip --target lib.
Voice assets are copied from --voice-assets, never from a user's cache/settings.
The output is a Python-3.12-dependent portable folder, like the v1 release.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from ship_monitor import __version__

FOLDERS = ("ship_monitor", "web", "vendor", "lib", "third-party", "docs")
FILES = ("app.py", "ED-Shield-Callout.exe", "ED-Ship-Monitor.exe", "ship-monitor.ico",
         "LICENSE", "NOTICE", "THIRD_PARTY.md", "README.md", "CHANGELOG.md", "TESTING.md",
         "create_shortcut.ps1", "run_demo.bat")
MODELS = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
VOICE_CONFIGS = frozenset({"kokoro_onnx/config.json"})
ALLOWED_DEPENDENCY_CONFIGS = {"tts/pylibs/" + path for path in VOICE_CONFIGS}
EXCLUDED = ("__pycache__", "*.pyc", "*.pyo", "*.log", "*.tmp", "*.lock", "*.part",
            ".git", ".venv", ".env", ".env.*", "cache", "voice-cache",
            "settings.json", "config.json", "session.json", "direct_url.json", "bin", "Scripts")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ignored(_directory, names):
    return {name for name in names if any(fnmatch.fnmatchcase(name.lower(), pattern.lower())
                                        for pattern in EXCLUDED)}


def copy_clean(source, destination, *, keep_configs=frozenset()):
    for path in source.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Release inputs cannot contain linked paths: {path}")
    def filter_names(directory, names):
        excluded = ignored(directory, names)
        # This is versioned library data, not the user's root config.json.
        return {name for name in excluded
                if (Path(directory) / name).relative_to(source).as_posix() not in keep_configs}

    shutil.copytree(source, destination, ignore=filter_names)


def build_release(root: Path, voice_assets: Path, output: Path, version: str) -> dict:
    required = [*(root / name for name in FOLDERS + FILES), root / "lib/webview",
                root / "lib/pythonnet/runtime/Python.Runtime.dll", voice_assets / "pylibs",
                *(voice_assets / "pylibs" / path for path in VOICE_CONFIGS),
                *(voice_assets / "kokoro" / name for name in MODELS)]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise ValueError("Required release dependencies missing: " + ", ".join(missing))
    bundle = output / f"ED-Shield-Callout-{version}" / "ED-Shield-Callout"
    archive = output / f"ED-Shield-Callout-{version}.zip"
    if bundle.exists() or archive.exists() or (output / "SHA256SUMS.txt").exists():
        raise FileExistsError(f"Release output exists; inspect it or choose a new --output: {output}")
    bundle.mkdir(parents=True)
    for name in FOLDERS:
        copy_clean(root / name, bundle / name)
    for name in FILES:
        shutil.copy2(root / name, bundle / name)
    copy_clean(voice_assets / "pylibs", bundle / "tts/pylibs", keep_configs=VOICE_CONFIGS)
    (bundle / "tts/kokoro").mkdir()
    for name in MODELS:
        shutil.copy2(voice_assets / "kokoro" / name, bundle / "tts/kokoro" / name)
    # Notices are explicit, not arbitrary files from someone's TTS directory.
    manifest = {p.relative_to(bundle).as_posix(): digest(p)
                for p in sorted(bundle.rglob("*")) if p.is_file()}
    if any(p not in ALLOWED_DEPENDENCY_CONFIGS and ignored("", [Path(p).name]) for p in manifest):
        raise ValueError("A forbidden runtime/private file reached the release")
    (bundle / "MANIFEST.sha256.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as stream:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                stream.write(path, "ED-Shield-Callout/" + path.relative_to(bundle).as_posix())
    checksum = digest(archive)
    # A release gets its own output directory; never silently replace another checksum.
    with (output / "SHA256SUMS.txt").open("x", encoding="ascii") as stream:
        stream.write(f"{checksum}  {archive.name}\n")
    return {"bundle": str(bundle), "archive": str(archive), "bytes": archive.stat().st_size,
            "sha256": checksum, "files": len(manifest)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice-assets",type=Path,required=True)
    parser.add_argument("--output",type=Path,default=ROOT/"dist")
    args=parser.parse_args()
    try:
        result = build_release(ROOT, args.voice_assets.resolve(), args.output.resolve(), __version__)
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(json.dumps(result, indent=2))


if __name__=="__main__":
    main()
