# Changelog

## 2.1.0 — 2026-12-31

- Shield Integrity shows an estimate to full based on sustained, recent increases
  in the active shield's percentage. Interruptions clear the estimate.
- The shield surface contracts and fragments on collapse, then reforms in a
  blue wave on restoration. Rebuild progress while offline is distinct from
  restored protection. No ship materials or audio are changed by these effects.
- Added a separate **Shield transitions** setting, on by default. The animations
  respect reduced motion, lost telemetry, ship changes and window visibility.

- Added a 60-second combined shield and hull history with gaps for missing data,
  independent overheating and danger alerts, and event times down to the second.
- Added soft, mirrored shield-envelope ripples on detected net shield loss.
  Larger drops create stronger, bounded waves; continuous fire is rate-limited.
  The effect reuses the existing shield mesh, with no new geometry/draw calls,
  no sound, camera shake, random impact point or claim of shot-direction data.
- Added **Settings → Shield damage ripples**, enabled by default. Windows
  reduced-motion suppresses the waves. Stale/offline shields, reconnects, hidden
  pages, model/session changes and shield-capacity changes reset the effect.
- New headless SwiftShader tests exercise the shader and all six hulls without
  opening app windows, attaching to the game, playing audio or using the game GPU.

## 2.0.0 — 2026-12-29

The Ship Monitor prototype becomes the main **ED Shield Callout** application
in the existing repository. This is a major interface change, not a silent
replacement of a user's legacy configuration.

### Added

- Standalone resizable WebView2/Three.js dashboard, live shield/hull integrity,
  shield MJ/history, official fuel/pips/configuration, and an event log.
- Automatic journal-driven ship selection across 41 supported identities.
- Six public Blender-authored **base-hull prototypes**: Federal Corvette,
  Python, Krait Mk II, Anaconda, Imperial Cutter and Cobra Mk III. Their editable
  sources are included in Git; all six remain works in progress. The other
  35 selections are explicitly stylized, and unknown ships use a generic label.
- Orbit/zoom, auto-rotation, wireframe, native keep-on-top and demo previews.
- Decorative supercruise, charging and hyperspace effects from official flight
  state, with reduced-motion support and an off switch.
- One-time backed-up import of supported legacy and Ship Monitor preferences.
- Python-dependent portable release with UI libraries and offline Kokoro/Bella
  assets, file manifest and ZIP checksum; no old installation required.

### Preserved / fixed

- Verified v1.5.7 read-only reader and threshold logic remain unmodified in
  `vendor/`; unknown game builds fail closed. No injection or memory writes.
- Unchanged Status.json files retain last-reported values while their polling
  lease and current game session remain valid, avoiding periodic disappearance.
- Native pin changes are dispatched on the Windows UI thread to avoid freezing.
- Rapid preview actions stay ordered; stale asynchronous models are disposed.
- Missing/stale telemetry and missing model assets have explicit fallback labels.

### Upgrade notes / limitations

- Python 3.12 x64 and WebView2 are still required; this is not a frozen EXE.
- Do not run v1 or Ship Monitor speech alongside v2. Demo never speaks automatic
  combat callouts. Existing enabled/disabled voice preferences are preserved.
- Legacy HUD overlay/tray controls, Piper/SAPI and interactive voice selection
  have not been ported. Keep v1 for those features; its source is in `legacy/`.
- Ship orientation is decorative, not live flight attitude or directional damage.
- Offline automated tests do not certify real-game transition timing, exact model
  fidelity, approval by Frontier, or long-session gameplay stability.

## 1.5.7 and earlier

Preserved in `legacy/`, the `legacy-v1.5.7` tag, and the existing Git history.
Earlier published release assets are retained on GitHub.
