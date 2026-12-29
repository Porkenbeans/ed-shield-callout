"""Open each saved .blend read-only in Blender and verify editable, local sources.

blender --background --python artwork/base-hulls/check_sources.py
No files are saved by Blender; only an isolated JSON audit report is written.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    catalog = json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))
    results = []
    for code, spec in catalog.items():
        source = HERE.parent / spec["slug"] / (spec["slug"] + ".blend")
        stats = json.loads((source.parent / "build-info.json").read_text(encoding="utf-8"))
        bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
        scene = bpy.context.scene
        assert scene["ship_code"] == code
        assert scene["model_status"] == "reference-prototype"
        assert not bpy.data.libraries, "External linked source library"
        assert not [image for image in bpy.data.images if image.packed_file or image.source == "FILE"], "Packed or linked picture"
        assert not [node for mat in bpy.data.materials if mat.node_tree
                    for node in mat.node_tree.nodes if node.type == "TEX_IMAGE"], "Copied texture"
        parts = [obj for obj in scene.objects if obj.type in {"MESH", "CURVE"}]
        assert len(parts) == stats["editable_parts"] >= 60
        assert len([obj for obj in scene.objects if obj.type == "CAMERA"]) == 4
        assert "01 Hull" in bpy.data.collections and "03 Cockpit" in bpy.data.collections
        assert any("nozzle" in obj.name.lower() or "emitter" in obj.name.lower() for obj in parts)
        assert all(math.isfinite(value) for obj in parts if obj.type == "MESH"
                   for vertex in obj.data.vertices for value in vertex.co)
        assert bpy.data.texts.get("README | BASE-HULL WORK IN PROGRESS")
        results.append({"code": code, "editable_parts": len(parts), "four_review_cameras": True,
                        "no_packed_or_linked_reference_images": True, "no_external_libraries": True})
    output = ROOT / "runtime/fleet-build/source-check.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"ok": True, "sources": results}, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "sources": results}, indent=2))


if __name__ == "__main__":
    main()
