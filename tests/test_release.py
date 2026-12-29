from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from tools.package_release import FILES, FOLDERS, MODELS, build_release, digest


def inputs(tmp_path):
    root, voice, output = tmp_path / "source", tmp_path / "voice", tmp_path / "output"
    root.mkdir()
    for name in FILES:
        (root / name).write_text("fixture " + name, encoding="utf-8")
    for name in FOLDERS:
        (root / name).mkdir()
        (root / name / "module.py").write_text("# fixture", encoding="utf-8")
    (root / "lib/webview").mkdir()
    (root / "lib/pythonnet/runtime").mkdir(parents=True)
    (root / "lib/pythonnet/runtime/Python.Runtime.dll").write_bytes(b"required native library")
    (voice / "pylibs").mkdir(parents=True)
    (voice / "pylibs/engine.py").write_text("# fixture", encoding="utf-8")
    (voice / "pylibs/kokoro_onnx").mkdir()
    (voice / "pylibs/kokoro_onnx/config.json").write_text('{"library_data": true}', encoding="utf-8")
    (voice / "kokoro").mkdir()
    for name in MODELS:
        (voice / "kokoro" / name).write_bytes(b"fixture model")
    return root, voice, output


def test_release_contains_offline_dependencies_and_manifest_but_no_personal_state(tmp_path):
    root, voice, output = inputs(tmp_path)
    for folder in (root / "web", voice / "pylibs"):
        for name in ("settings.json", "session.json", "config.json", "example.log", ".env", "direct_url.json"):
            (folder / name).write_text("PRIVATE SENTINEL", encoding="utf-8")
        (folder / "__pycache__").mkdir()
        (folder / "__pycache__/test.pyc").write_bytes(b"private")
    (voice / "kokoro/config.json").write_text("private model-adjacent settings", encoding="utf-8")
    (voice / "personal.md").write_text("private notes", encoding="utf-8")
    # A dependency's runtime folder is not the app's ignored runtime/ output.
    result = build_release(root, voice, output, "test")
    bundle = Path(result["bundle"])
    manifest = json.loads((bundle / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    assert manifest["tts/kokoro/voices-v1.0.bin"] == digest(voice / "kokoro/voices-v1.0.bin")
    assert "lib/module.py" in manifest and "vendor/module.py" in manifest
    assert "lib/pythonnet/runtime/Python.Runtime.dll" in manifest
    assert "tts/pylibs/kokoro_onnx/config.json" in manifest
    assert "third-party/module.py" in manifest and "run_demo.bat" in manifest
    for relative, checksum in manifest.items():
        assert digest(bundle / relative) == checksum
        assert b"PRIVATE SENTINEL" not in (bundle / relative).read_bytes()
    assert not (bundle / "tts/personal.md").exists()
    assert not (bundle / "tts/kokoro/config.json").exists()
    with zipfile.ZipFile(result["archive"]) as archive:
        assert set(archive.namelist()) == {"ED-Shield-Callout/" + p for p in manifest} | {
            "ED-Shield-Callout/MANIFEST.sha256.json"}
    assert result["sha256"] == digest(Path(result["archive"]))


def test_release_validates_before_creating_output_and_refuses_to_overwrite(tmp_path):
    root, voice, output = inputs(tmp_path)
    model = voice / "kokoro" / MODELS[0]
    model.unlink()
    with pytest.raises(ValueError, match="missing"):
        build_release(root, voice, output, "test")
    assert not output.exists()
    model.write_bytes(b"fixture")
    result = build_release(root, voice, output, "test")
    before = Path(result["archive"]).read_bytes()
    with pytest.raises(FileExistsError):
        build_release(root, voice, output, "test")
    assert Path(result["archive"]).read_bytes() == before


@pytest.mark.parametrize("relative", ["lib/pythonnet/runtime/Python.Runtime.dll", "pylibs/kokoro_onnx/config.json"])
def test_release_fails_before_output_if_required_runtime_data_is_missing(tmp_path, relative):
    root, voice, output = inputs(tmp_path)
    base = root if relative.startswith("lib/") else voice
    (base / relative).unlink()
    with pytest.raises(ValueError, match="missing"):
        build_release(root, voice, output, "test")
    assert not output.exists()
