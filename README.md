# ED Shield Callout

**Live shield and hull voice callouts with a standalone 3D ship window.**

**Version 2.1.0** adds an estimated time to full charge, shield damage ripples,
collapse and restoration animations, and a combined shield and hull history.
The resizable Windows dashboard uses the same reader and warning thresholds as
version 2.0.0.

[Download the latest release](https://github.com/Porkenbeans/ed-shield-callout/releases/latest)
· [Changes](CHANGELOG.md) · [Testing](TESTING.md) · [Credits](THIRD_PARTY.md)

![ED Shield Callout 2 dashboard with simulated telemetry](docs/dashboard.png)

*Demo flight shown. Live mode uses your detected ship and actual available telemetry.*

## Install

Requires **64-bit Windows 10/11**, **64-bit Python 3.12**, and the **Microsoft
Edge WebView2 Runtime**. Python and WebView2 are not bundled. Blender is not
needed to run the app.

1. Download **[ED-Shield-Callout-2.1.0.zip](https://github.com/Porkenbeans/ed-shield-callout/releases/download/v2.1.0/ED-Shield-Callout-2.1.0.zip)**.
   GitHub's automatic source archives omit the voice assets and installed libraries.
2. Extract the complete folder somewhere writable. Do not run it inside the ZIP
   or move the EXE away from `app.py`, `lib/`, `web/`, `vendor/` and `tts/`.
3. Run **`ED-Shield-Callout.exe`**. UI libraries, the offline Kokoro model and
   voices are included; no pip install or old Callout installation is required.
4. Optionally run `create_shortcut.ps1` to create **ED Shield Callout** on your
   desktop. If that shortcut already exists, the script backs it up first.

This is a Python-dependent portable release, **not** a fully standalone EXE.
If Python is installed in an unusual location, set `ED_SHIELD_PYTHON` to the
Python 3.12 executable or its installation folder.

## Upgrading

**From 2.0.0:** Close Callout, extract the release to a new folder, and launch
`ED-Shield-Callout.exe` there. Run `create_shortcut.ps1` if you use a desktop
shortcut. Your existing v2 settings carry over. Both new shield effects default
to on and have separate switches in Settings.

### From 1.x or Ship Monitor

Close the old app before enabling speech in v2, otherwise both may announce.
Extract v2 into a **new folder**, not over your working v1 installation. Keep
the old folder and shortcut as a rollback until you have checked v2 in-game.

On the first normal launch, v2 reads the legacy desktop installation's
`config.json` and, if present, `%LOCALAPPDATA%\EDShipMonitor\settings.json`.
It imports validated reader thresholds and supported voice/UI preferences into
`%LOCALAPPDATA%\EDShieldCallout\settings.json`. Prototype voice/UI choices take
precedence; bundled voice assets are preferred. Original files are never edited,
and exact settings copies are kept under `migration-backup/` in the v2 data
folder. Existing v2 settings are never overwritten. Custom legacy installation
paths can be imported explicitly with `tools/migrate_settings.py` in a source
checkout before the first normal launch.

New installations enable callouts by default; imported enabled/disabled voice
preferences are preserved. Bella (`af_bella`) is the default voice. Demo mode
never speaks automatic combat warnings. The old HUD overlay, tray controls,
Piper/SAPI backends and interactive voice picker remain available in **v1**.
Legacy source is retained in `legacy/` and Git history.
Reverting means closing v2 and reopening the preserved v1 shortcut/folder; v2
does not change v1 settings.

## Launch

Double-click **ED Shield Callout** on the desktop, or run `ED-Shield-Callout.exe`
in this folder. This opens a normal, resizable Windows window, not an in-game
overlay or a browser tab. It can run on another monitor and remain visible
while the game is unfocused. Pin it with the top-right pin button if desired.

- **Live telemetry** starts automatically and waits for the game/your ship.
- The **ship hologram now follows your commander automatically**. The app reads
  the active ship code from `LoadGame`, `Loadout`, and `ShipyardSwap`, selects a
  matching silhouette at startup, and replaces it on ship changes without a
  restart. Model selection does not depend on the shield reader being locked.
  Camera position, auto-rotation and wireframe preferences survive a ship swap.
- **Demo flight** is an explicitly labelled simulated shield-loss/recovery
  sequence. The demo does not attach to the game and never speaks automatic
  combat callouts. `run_demo.bat` starts the program in demo mode. Its **Preview
  ship** selector lets you inspect the models; live mode never accepts a manual
  ship override.
- Drag the ship to orbit, scroll to zoom, toggle auto-rotation/wireframe, or
  reset the camera. The model's orientation is decorative, not flight attitude.
- **Recharge ETA** in Shield Integrity estimates time to 100% at the recent
  rate. After at least two seconds of sustained gains, the display shows
  approximately `mm:ss` (or `h:mm:ss`). Damage, a pause, loss of telemetry,
  a ship change or a change in capacity clears the estimate. A broken shield
  can have positive MJ; its rebuild rate isn't used to predict time to full.
- **Settings → Shield transitions** controls the red, fragmenting collapse
  and blue sweep when protection returns. It is independent of damage ripples.
  Windows reduced motion suppresses both. In **Demo flight**, look for collapse
  at 31 seconds, restoration just after 37 seconds and the ETA around 40 seconds.
- **Shield damage ripples** add soft waves across the shield when
  its net strength drops. Larger drops make stronger waves, not one flash per
  bullet. The effect is global—not an impact-location or shot-direction display.
  **Settings → Shield damage ripples** switches it off; Windows reduced-motion
  suppresses it automatically. Recharge, reconnects, swaps and offline/stale
  shields do not invent impacts. There is no added sound or camera shake.
- **Travel effects follow your flight automatically**: cyan streaming trails
  in supercruise, a blue-violet tunnel in hyperspace, and restrained rings while
  the FSD is charging. They surround the ship without changing its materials or
  the shield envelope. **Settings → Travel effects** turns the visual layer off;
  Windows' reduced-motion preference uses a still, dimmer cue instead. There is
  no added sound, camera shake or strobing.
- **Demo flight → Travel** previews normal space, charging, supercruise and
  hyperspace without touching the game or enabling automatic voice callouts.
- **Six ships now have local Blender-authored base hulls**, labelled
  **BASE HULL · PROTOTYPE**: Federal Corvette, Python, Krait Mk II, Anaconda,
  Imperial Cutter and Cobra Mk III. They use neutral opaque materials without
  cosmetics, ship kits, paint wear or fitted weapons. These are reference-modeled
  prototypes, not extracted or certified exact game meshes. Other ships remain
  stylized. Editable `.blend` sources and reference notes live in `artwork/`;
  Blender is not required to run the companion.
- Shield percentage, current/max MJ and hull integrity use the copied reader.
  Fuel, distributor pips and configuration flags use official Status.json;
  ship identity and location come from official journals.
- The last 60 seconds of shield and hull readings share a graph: solid teal for
  shields, dashed amber for hull. Missing readings appear as gaps. Event times
  include seconds. Overheating and danger alerts appear independently above the
  ship. Both are visible together around seconds 24–29 of Demo flight.
- **Settings → Voice callouts** enables or mutes offline speech. **Test voice**
  plays an explicit sample only after the voice engine is ready. Do not run
  another Callout/Ship Monitor instance with speech enabled at the same time.
- Closing the window stops this app and its own worker processes.

## Settings and local data

Source and launch files live entirely in this folder. Mutable state belongs to:

```text
%LOCALAPPDATA%\EDShieldCallout\
  settings.json       voice/pin/journal/validated reader preferences
  migration.json      first-launch import report
  migration-backup\   exact copies of previous settings, when found
  ship-monitor.log    diagnostic log (historical internal filename)
  voice-cache\        synthesized speech cache
  voice-temp\         temporary speech output
  webview\            this app's embedded renderer data
```

The release includes its own reader, speech worker, libraries and voice assets.
It does not import code from the old desktop installation or alter that app's
config, logs, cache, HUD position or singleton lock. Python bytecode writes are
disabled, including in the synthesis worker. Source-only installations can set
`voice_assets` to a compatible Kokoro TTS folder; without models, telemetry still
works and unavailable speech is reported honestly. Never publish the local
`session.json`, its temporary capability URL, or your settings/journals.

## Limits and honest display

- There are **41 ship-specific selections**: **six reference-modeled base hulls**
  and **35 original stylized profiles**, including Sidewinder, Type-9 and Orca.
  This is the app's supported selection count, not a claim to cover every ship
  currently in the game. These are **not** extracted game assets, certified exact
  replicas, real-scale comparisons, or copies of your paint/livery. If a local GLB
  cannot load, the app explicitly labels its stylized fallback instead of
  claiming the base asset is visible. Late asynchronous loads cannot replace
  a different selected ship or a closed scene.
  Unknown/new ships use a clearly labelled **generic fallback** instead of
  pretending an unrelated model is the right one. Fighters/SRVs are not tracked
  as separate playable craft by this main-ship display.
- The reader supplies overall shield/hull health, not directional damage or
  full flight attitude. Shield effects reflect overall integrity only.
- Precise shield percentage still requires the existing **read-only process
  reader**. There is no injection, process-memory write or game control.
- Known executable builds use the existing verified profiles. Unknown builds
  fail closed. This program does not discover or guess new offsets.
- Missing/stale readings are explicitly shown as waiting or disconnected,
  never silently replaced with demonstration data.
- Using a separate window does not change Frontier's rules about third-party
  process-reading tools; no claim of official approval is made.
- The UI and renderer work offline. A loopback-only server binds to 127.0.0.1
  on a random port with a per-run capability URL, host/origin checks and no
  third-party page resources. It is not exposed to the LAN.

## Installation / rebuilding

For a source checkout, `setup.bat` creates this folder's `.venv`, installs UI
dependencies and builds the launcher. Voice models are supplied separately or
taken from the full release; setup does not silently download them.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\create_shortcut.ps1
```

The shortcut creator backs up an existing `ED Shield Callout.lnk` before
replacing it. The compiled EXE is a small no-console Python launcher; keep it
with the complete folder. `ED-Ship-Monitor.exe` is only a compatibility alias.

To build the portable release after installing UI dependencies into `lib/`:

```powershell
py -3.12 -m pip install --target lib -r requirements.txt
py -3.12 -B tools/package_release.py --voice-assets C:\path\to\tts --output dist\v2.1.0
```

Packaging uses an explicit source allowlist and creates a per-file SHA-256
manifest plus a ZIP checksum. It excludes user settings, logs, caches, virtual
environments and reference-image downloads. Editable Blender assets are public
in `artwork/` in the source repository; only compact GLBs are needed in the app.

### Tests and local development

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --test tests\ship_models.test.mjs
node --test tests\ship_assets.test.mjs
node --test tests\action_queue.test.mjs
node --test tests\shield_ripples.test.mjs
node --test tests\shield_transitions.test.mjs
.\.venv\Scripts\python.exe tools\smoke_ship_models.py
.\.venv\Scripts\python.exe -B tools\smoke_base_hull.py
.\.venv\Scripts\python.exe -B tools\smoke_fleet.py
.\.venv\Scripts\python.exe -B tools\smoke_desktop.py
.\.venv\Scripts\python.exe -B tools\smoke_launcher.py
.\.venv\Scripts\python.exe -B tools\smoke_travel.py
.\.venv\Scripts\python.exe -B tools\smoke_status.py
.\.venv\Scripts\python.exe -B tools\smoke_shield_ripples.py
.\.venv\Scripts\python.exe -B tools\smoke_shield_cycle.py
node --test tests\travel_effects.test.mjs
.\.venv\Scripts\python.exe app.py --demo
.\.venv\Scripts\python.exe app.py --browser --demo --data-dir runtime\demo
```

`--browser` is a developer/test mode, not the normal desktop launcher. It prints
the current local test URL. An alternate `--data-dir` isolates test settings,
logs and locks from the normal companion. Do not publish `session.json` or its
temporary URL. Demo mode is not saved as the default for the next normal run.

The native smoke tests briefly open and close their own demo windows. They use
isolated settings under `runtime/native-test/` and `runtime/launcher-test/`, not
your normal companion settings. The native renderer test exercises both the
header pin and the Settings switch through the page and local HTTP server,
checks the actual Windows topmost flag, and verifies that controls and telemetry
continue working afterward. Pin changes are dispatched to the Windows UI thread
to avoid the earlier cross-thread freeze. These checks do not enable speech or
attach to the game. JSON results and browser captures stay under `runtime/`.

### Reviewing the Corvette prototype

1. Start `run_demo.bat`, keep **Preview ship → Federal Corvette**, and turn off
   auto-rotation while inspecting the silhouette. Drag to check the foredeck,
   bridge, sides and rear engines; scroll to zoom.
2. Confirm **BASE HULL · PROTOTYPE** is shown. This is a reference-modeled base
   ship, not a claim of an exact in-game mesh. The editable source is
   `artwork/federal-corvette/federal-corvette.blend`.
3. Try the header pin and **Settings → Keep on top**, then orbit or toggle
   wireframe to check that the window remains responsive.
4. Use the demo selector to compare another ship, then return to the Corvette.
   Other ships are still labelled stylized; your camera and view preferences
   should remain intact.

Visual fidelity needs comparison and feedback from the user before expanding
the detailed-asset set. Automated checks verify rendering and lifecycle behavior,
not a game-exact shape. Live gameplay and long-session stability are separate
manual checks; the offline test results do not certify them.

### Public work-in-progress ship models

| Automatic ship code | Base-hull source | Current status |
|---|---|---|
| `federation_corvette` | `artwork/federal-corvette/federal-corvette.blend` | Existing reference prototype, unchanged |
| `python` | `artwork/python/python.blend` | New reference prototype |
| `krait_mkii` | `artwork/krait-mk-ii/krait-mk-ii.blend` | New reference prototype |
| `anaconda` | `artwork/anaconda/anaconda.blend` | New reference prototype |
| `cutter` | `artwork/imperial-cutter/imperial-cutter.blend` | New reference prototype |
| `cobramkiii` | `artwork/cobra-mk-iii/cobra-mk-iii.blend` | New reference prototype |

After installing a newer version, restart Callout to load its updated assets.
No Blender installation or game restart is needed. Normal live
mode automatically selects these assets when the journal reports that ship.
There is no Corvette-ownership requirement. **Demo flight → Preview ship** marks
the six detailed selections with **· base hull** for inspection without changing
ships in-game. Automatic combat speech remains muted in demo mode.

Each new ship has independently authored geometry, not a resized Corvette.
The Python/Anaconda variants, Krait Phantom and Cobra Mk IV/V remain separate,
stylized selections rather than being incorrectly assigned these models.
Camera, wireframe, shield envelope and travel effects continue across swaps.
Missing assets retain an explicitly labelled ship-specific stylized fallback.

`artwork/base-hulls/README.md` and `catalog.json` document the offline build,
reference links, landmarks and per-ship limitations. The models remain works
in progress; front/rear/side/top renders are generated under
`runtime/fleet-build/`, and browser comparisons under `runtime/fleet-test/`.

### Travel-state behavior

The visual cues use the documented `Status.json` supercruise, FSD charging and
`fsdJump` flags, plus newly observed `StartJump`, `FSDJump`, `SupercruiseEntry`
and `SupercruiseExit` journal events. `StartJump` is a countdown/charging cue,
not proof the ship is already in hyperspace. Historical journals are not
replayed to start an effect. Taxi, multicrew, fighter/SRV and on-foot states
do not animate the stored main ship as if it were flying that trip.

Flight state is independent of the shield reader, so an official flight cue
can remain visible while shield percentages are waiting or stale.
**Status.json is a change-driven snapshot, not a five-second heartbeat.** Its
last reported fuel, pips, flags and normal/supercruise state remain usable while
the file is successfully polled and the same game session/process is alive.
An unchanged file is not unnecessarily reparsed or periodically blanked.
The current process's creation time and the latest `LoadGame` timestamp guard
against reusing an earlier session's file.

The polling lease is only 1.5 seconds: missing files, persistent invalid writes
or a stalled polling loop cannot keep a snapshot live. Brief partial writes
retain the last good snapshot within that lease to avoid another kind of flash.
New journal entry/exit events take precedence over the pre-transition status
revision. Arrival, exit, ship/session changes, shutdown or backend loss clear
the relevant effect. Unchanged transient charging and hyperspace flags are
additionally capped at 30 and 90 seconds respectively unless a new status
revision confirms them; this does not impose a timeout on steady supercruise.
No change was made to the vendored reader's independent, age-bounded fuel hints.

These are original, decorative animations, not captured game visuals, a speed
measurement, an actual flight-attitude display or a recreation of the game's
witch-space sequence. No game assets are extracted or downloaded.

References: [Status file flags](https://elite-journal.readthedocs.io/en/latest/Status%20File.html)
and [travel events](https://elite-journal.readthedocs.io/en/latest/Travel.html).

### Status-persistence regression

The five-second status expiry caused travel effects, fuel, pips and configuration
flags to disappear between the game's less frequent `Status.json` writes. The
fix retains the last reported snapshot while the same session is alive and file
polling succeeds, without changing shield thresholds or voice preferences.

This fix is included in v2. Bella's imported enabled preference is preserved.
Keep the old application closed while testing v2 callouts.

For a gameplay check, remain in supercruise for at least 20–30 seconds. The travel
effect, fuel, pips and configuration flags should no longer periodically vanish;
leaving supercruise should still clear the effect promptly. These are last-reported
official values, not a claim that the game writes a new sample every display frame.

`tools/smoke_status.py` checks this offline with a mocked process and reader,
an initially two-minute-old status file left unchanged for another 12 seconds,
then real flag changes, a journal exit, invalid data, recovery and process exit.
It uses isolated settings, never accesses the game and plays no audio. Its report
and capture are saved under `runtime/status-test/`. This regression check does
not replace checking actual in-game transition timing.

## License

Application code: GPL-3.0-or-later. This is a clearly marked separate derivative. Original
copyright, attribution, source URL and additional terms are preserved in
`NOTICE`; the full license is in `LICENSE`. See `THIRD_PARTY.md` for provenance
and the bundled Three.js license.

The six reference-modeled base hulls and editable Blender sources are published
as **works in progress**, to be improved over time. They are newly authored
reference approximations, not extracted game meshes or certified exact replicas.
No reference pictures are redistributed as textures or packed images. Elite
Dangerous, its ship names and underlying designs belong to Frontier
Developments. This fan project is not affiliated with or endorsed by Frontier;
publishing the new geometry does not grant rights in Frontier's designs.
