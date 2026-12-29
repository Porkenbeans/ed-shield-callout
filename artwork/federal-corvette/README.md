# Federal Corvette — work-in-progress base-hull prototype

This is a Blender-authored reference reconstruction for ED Shield Callout.
Its editable source and runtime GLB are public works in progress, not an
extracted game mesh, an official Frontier asset, or a claim of a pixel-perfect
or manufacturing-accurate replica. Five other ships have base-hull prototypes;
the other supported selections remain stylized.

## Scope

- Base hull, long foredeck channel, tiered bridge, swept aft planes, two main
  engine nozzles, structural panel divisions and closed equipment hatches.
- Neutral, opaque materials. No paint jobs, decals, paint wear, ship kits,
  deployed weapons, outfit-dependent equipment or invented damage textures.
- Reference proportions: 167.8 m long, 87.2 m wide, 28.3 m tall. These are design
  targets from Frontier's specifications, not proof every authored vertex is
  accurate. Hidden surfaces and small details remain approximate.
- The runtime asset is centered and uniformly scaled to the existing six-unit
  display size; it is not a real-scale comparison between ships.

## Files and rebuilding

- `federal-corvette.blend`: editable, named components, neutral materials,
  reference notes and review cameras. No reference images are packed into it.
- `build_corvette.py`: reproducible mesh-authoring script; no imported meshes,
  automated tracing, online dependency or game-file access.
- `../../web/assets/ships/federal-corvette.glb`: self-contained runtime mesh.
- `build-info.json`: build statistics, not a fidelity certification.

Using the already installed Blender 5.3:

```powershell
& 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe' --background --python .\build_corvette.py
```

Add `-- --render` for front/rear/top/side review renders under
`../../runtime/corvette-build/`. Blender is not needed to run Callout.

## Visual references

Consulted as visual references, not imported as model geometry or textures:

1. Frontier's Federal Corvette ship page and official overview image:
   https://www.elitedangerous.com/en-US/equipment/starships/federal-corvette
   https://cms-cdn.zaonce.net/2024-04/ed_fedcorvette_shipyard.jpg
2. Lars Bodin's Corvette screenshots (front/side and rear):
   https://lars-bodin.dk/?p=1553
3. Elite Dangerous Ship Anatomy, top/bottom structural reference, original
   illustrations credited there to Anton Natarov and CMDR Radiumio:
   https://siriuscorp.cc/edsa/

Reference pictures used for local comparison stay under ignored `runtime/`;
none are bundled in the application asset. No third-party ship model package
was downloaded or used. Elite Dangerous and the Federal Corvette design belong
to Frontier Developments. Publishing this work in progress does not grant rights
in Frontier's designs or make it an officially approved third-party asset library.
