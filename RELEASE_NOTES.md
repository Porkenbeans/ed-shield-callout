# ED Shield Callout 2.0.0 — 3D desktop edition

ED Shield Callout now uses the standalone **3D Ship Monitor dashboard** as its
main interface, in the same repository with the original history preserved.

## Download and run

Download **ED-Shield-Callout-2.0.0.zip**, extract the **whole folder**, then run
`ED-Shield-Callout.exe`. The release includes UI libraries and offline
Kokoro/Bella voice assets. No old installation or pip setup is needed.

**Still required:** 64-bit Windows 10/11, **Python 3.12 x64**, and Microsoft's
Edge **WebView2 Runtime**. Python and WebView2 are not bundled; this is not a
frozen, single-file EXE. Blender is not required to use the application.

`SHA256SUMS.txt` verifies the download; `MANIFEST.sha256.json` inside the bundle
lists the application/dependency files. GitHub's automatic source ZIP does not
include the large voice assets or preinstalled UI libraries.

## What's new

- A resizable, pinnable 3D desktop window with live shield/hull percentages,
  shield MJ and history, fuel, distributor pips, configuration and recent events.
- Automatic ship selection from official journals; orbit/zoom, wireframe and
  auto-rotation controls; explicit demo previews with no automatic combat speech.
- **Six public work-in-progress Blender base hulls:** Federal Corvette, Python,
  Krait Mk II, Anaconda, Imperial Cutter and Cobra Mk III. Editable `.blend`
  sources and authoring scripts are in `artwork/` in the source repository.
- **35 additional stylized selections**, clearly labelled fallbacks, and an
  explicit generic model for unknown ship identities. Models will improve over
  time; they are not extracted or certified game-exact meshes.
- Decorative supercruise, hyperspace and charging effects from official flight
  state, with an off switch and reduced-motion support.
- Backed-up one-time migration of supported v1/Ship Monitor preferences.

## Upgrading and rollback

1. **Close v1 and the old Ship Monitor** before running v2 with voice enabled.
2. Extract into a new folder. Keep your working v1 folder and shortcut intact
   until you are happy with the replacement.
3. On first normal launch, supported legacy settings and prototype preferences
   are copied into `%LOCALAPPDATA%\EDShieldCallout`. Originals remain unchanged;
   exact settings backups and an import report are kept there. Existing v2
   settings are never overwritten. See the README for custom installation paths.
4. The shortcut creator backs up an existing ED Shield Callout shortcut before
   switching it to v2. To roll back, close v2 and open the preserved v1 shortcut.

Bella remains the default; imported voice enabled/disabled choices are
preserved. Fresh normal installs enable speech. Do not enable speech in both
applications at once.

## Verification and known limits

- **100 Python tests and 70 JavaScript tests passed**, including migration,
  dependency-data packaging, all supported ship profiles, travel and lifecycle.
- Native Windows tests cover the actual topmost flag and continued control/
  telemetry responsiveness after pinning. Offline browser tests cover all six
  detailed hulls, missing-asset recovery and travel/status behavior.
- The portable release is tested with base Python rather than a development
  venv, including its native window, local assets and offline Bella synthesis.
  Voice-test WAVs are not played automatically.
- The verified v1.5.7 reader is retained unmodified. Unknown executable builds
  fail closed. There is no injection, game-memory write or game control.
- Legacy overlay/tray controls, Piper/SAPI backends and the interactive voice
  picker have not been ported. Their source is preserved under `legacy/` and
  the `legacy-v1.5.7` tag; older GitHub release assets are retained.
- Flight attitude and directional damage are not available. Ship rotation and
  travel visuals are decorative. Real gameplay, long-session behavior and model
  fidelity still need manual review; offline checks do not certify them.

Elite Dangerous and its ship designs/names belong to Frontier Developments.
This fan project is not affiliated with or endorsed by Frontier. Publishing
these newly authored prototypes does not grant rights in Frontier's designs.
