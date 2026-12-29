"""Blender: update publication notes only; preserve every mesh and runtime GLB.

blender --background --python tools/update_asset_notes.py
Original editable files are copied to ignored runtime/asset-note-backups first.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]


def geometry_signature():
    signature = hashlib.sha256()
    for mesh in sorted(bpy.data.meshes, key=lambda mesh: mesh.name):
        signature.update(mesh.name.encode())
        for vertex in mesh.vertices:
            signature.update(repr(tuple(vertex.co)).encode())
        for polygon in mesh.polygons:
            signature.update(repr(tuple(polygon.vertices)).encode())
    return signature.hexdigest()


def main():
    catalog = json.loads((ROOT / "artwork/base-hulls/catalog.json").read_text(encoding="utf-8"))
    slugs = ["federal-corvette", *(spec["slug"] for spec in catalog.values())]
    backup = ROOT / "runtime/asset-note-backups"
    backup.mkdir(parents=True, exist_ok=True)
    results = []
    for slug in slugs:
        path = ROOT / "artwork" / slug / (slug + ".blend")
        original = backup / path.name
        if not original.exists():
            shutil.copy2(path, original)
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
        before = geometry_signature()
        bpy.context.preferences.filepaths.save_version = 0
        scene = bpy.context.scene
        scene["release_status"] = "Public work in progress; no rights in Frontier's ship designs are granted"
        if slug == "federal-corvette":
            scene["status"] = "Public work-in-progress reference prototype, not an extracted or exact game mesh"
        for text in bpy.data.texts:
            if "PRIVATE" in text.name:
                text.name = "ABOUT THIS WORK IN PROGRESS" if slug == "federal-corvette" else "README | BASE-HULL WORK IN PROGRESS"
                text.clear()
                text.write((path.parent / "README.md").read_text(encoding="utf-8"))
                if slug != "federal-corvette":
                    text.write("\n\n" + (ROOT / "artwork/base-hulls/README.md").read_text(encoding="utf-8"))
        assert geometry_signature() == before, "Note update changed geometry"
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
        results.append({"ship": slug, "geometry_unchanged": True})
    (backup / "result.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
