# Attribution and provenance

**ED Shield Callout 2** is the maintainer-authorized 3D successor to the 1.x
application in the same repository. It was developed as the separate Ship
Monitor prototype. The interface, launcher and adapters are modified/new work;
the vendored 1.5.7 reader and worker remain unmodified. This is not a Frontier
product and no Frontier endorsement is claimed. Original notices are preserved.

## ED Shield Callout 1.5.7

- Copyright (C) 2026 Porkenbeans.
- https://github.com/Porkenbeans/ed-shield-callout
- GPL-3.0-or-later with the original additional terms preserved in `NOTICE`.
- `vendor/ed_shield_callout.py` and `vendor/kokoro_worker.py` are **unmodified
  snapshots** of the user's existing source. Their copyright and SPDX notices
  are preserved. The original `LICENSE` and `NOTICE` are included verbatim.
- The copied engine credits EliteDangerousAccess for its existing verified
  read-only reader approach; this companion adds no offsets or memory writes.
- New code adapts the reader and threshold state machine. It never calls the
  original application's `main()`, `run_live()`, HUD, tray or singleton mutex.
- The full release bundles Kokoro models and installed voice libraries. The
  source repository excludes those large binaries; synthesis uses the copied
  worker and the v2 per-user cache/temp paths.

## Three.js 0.170.0

- Copyright © 2010–2024 three.js authors. MIT license.
- https://github.com/mrdoob/three.js
- Bundled as `web/vendor/three.module.min.js` for fully local rendering.
- The matching r170 `loaders/GLTFLoader.js` and `utils/BufferGeometryUtils.js`
  are also vendored. Their only local changes are the `three` import paths;
  sources: `https://github.com/mrdoob/three.js/tree/r170/examples/jsm/`.
- Full license: `web/vendor/THREE-LICENSE.txt`.

## pywebview and installed dependencies

pywebview (BSD-3-Clause) and its dependencies are installed in the source
environment's `.venv`, or in the portable release's `lib/`. Their package
metadata and license files are retained in the bundled distributions.
The Windows renderer uses Microsoft's installed WebView2 Runtime. No cloud or
remote rendering service is involved.

## Ship-specific holograms

`web/ship-models.js` contains original procedural silhouettes selected using
official journal ship identifiers. No game models or textures were extracted
or downloaded. The profiles are stylized approximations, not official assets
or exact replicas. Elite Dangerous and its ship names belong to Frontier.

## Kokoro speech and bundled voice dependencies

- [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M), by hexgrad: Apache-2.0
  model weights. ONNX model and voice embeddings are from the
  [kokoro-onnx model-files-v1.1 release](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1).
  License: `third-party/APACHE-2.0.txt`; further provenance:
  `third-party/KOKORO.md`. Bella (`af_bella`) is one of the supplied voices.
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx): MIT; its license
  remains under `tts/pylibs/kokoro_onnx-*.dist-info/licenses/`.
- ONNX Runtime, NumPy, phonemizer, eSpeak NG, and the other installed voice
  dependencies retain their own package notices/licenses under `tts/pylibs/`.
  eSpeak NG is GPL-3.0-or-later; source: https://github.com/espeak-ng/espeak-ng.
  phonemizer is GPL-3.0-or-later; source: https://github.com/bootphon/phonemizer.
  The inherited voice-library set can contain unused Piper support; those
  packages keep their own licenses and Piper is not a v2 selectable backend.
- No online speech service, background voice download or cloned custom voice
  is used by the app. Voice assets are opened locally; generated WAVs stay in
  the user's v2 data folder.

## Public work-in-progress Federal Corvette

`artwork/federal-corvette/` contains newly authored mesh-generation source and
an editable Blender file. `web/assets/ships/federal-corvette.glb` is its compact,
self-contained runtime export. No ship mesh, game texture or model package was
extracted, imported or downloaded. Public reference pictures were consulted
for shape and proportions; their source links and the limits of the
reconstruction are recorded in the artwork README. Pictures are not packed
into the .blend or used as runtime textures.

This is a public base-hull reference prototype, not a verified exact replica.
It has no commander paint jobs, decals, wear or ship kits. Its geometry and
editable source are included as work in progress. Frontier's underlying design
rights remain separate; this document and the code license grant no rights in
Frontier's designs or trademarks.

## Public work-in-progress multi-ship Blender batch

`artwork/base-hulls/build_fleet.py` authors the Python, Krait Mk II, Anaconda,
Imperial Cutter and Cobra Mk III as separate base hulls. Each sibling artwork
folder contains the editable `.blend` and build statistics; the compact runtime
GLBs live in `web/assets/ships/`. The Corvette's original asset is unchanged.

The per-ship source links and published dimension references are recorded in
`artwork/base-hulls/catalog.json`. Official Frontier overview pictures and the
top/bottom illustrations at <https://siriuscorp.cc/edsa/> were consulted visually.
The latter are credited there to **Anton Natarov and CMDR Radiumio**, hosted by
Cmdr Winter Ihernglass. No reference path data is converted to geometry, and no
picture, ship mesh or texture is imported into the build or runtime exports.
Optional reference-image downloads remain in ignored local `runtime/` only.

All five additions are public reference prototypes with approximate fine
details and neutral materials, to be improved over time. No commander cosmetics
are included. Frontier's underlying design rights remain separate from newly
authored code and geometry; publication is not a claim of permission from or
affiliation with Frontier. No third-party reference pictures are redistributed.
