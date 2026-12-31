# Testing ED Shield Callout 2

Use Python 3.12 x64 on Windows and install `requirements-dev.txt` in `.venv`.
Tests use fixtures/isolated settings; they must not attach to the game or play
automatic audio. The release voice check synthesizes a WAV without playing it.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q
node --test tests/action_queue.test.mjs tests/ship_models.test.mjs tests/ship_assets.test.mjs tests/travel_effects.test.mjs
node --test tests/shield_ripples.test.mjs
node --test tests/shield_transitions.test.mjs
.\.venv\Scripts\python.exe -B tools/smoke_shield_ripples.py
.\.venv\Scripts\python.exe -B tools/smoke_shield_cycle.py
.\.venv\Scripts\python.exe -B tools/smoke_desktop.py
.\.venv\Scripts\python.exe -B tools/smoke_launcher.py
.\.venv\Scripts\python.exe -B tools/smoke_fleet.py
.\.venv\Scripts\python.exe -B tools/smoke_status.py
.\.venv\Scripts\python.exe -B tools/smoke_travel.py
```

Python checks cover reader/telemetry lifecycle, journal selection, status leases,
travel transitions, migration, speech isolation, local HTTP security, packaging
and the unchanged vendored reader. JavaScript checks cover all 41 ship profiles,
six self-contained base assets, bounded geometry, asynchronous disposal, missing
asset fallback, ordered controls and reduced motion.

Native tests briefly open and close isolated demo windows. They check a real
responsive WebView2 renderer, the Windows topmost flag and continued telemetry
after pin/wireframe changes. Browser captures and JSON reports stay in ignored
`runtime/`. Never upload `session.json`, capability URLs or personal settings.

## Portable bundle gate

```powershell
.\.venv\Scripts\python.exe -B tools/smoke_release.py --bundle dist/v2.1.0/ED-Shield-Callout-2.1.0/ED-Shield-Callout
```

This verifies the per-file manifest, launches the packaged EXE in demo with an
isolated data directory using a base Python interpreter, checks local UI/assets,
renders all six packaged GLBs, and synthesizes a short Bella WAV using only the
packaged worker/libraries/models. It never plays that WAV or touches game memory.
The native source smoke separately exercises pinning and control responsiveness.

## Manual gameplay gate

After installing, check normal live mode, shield/hull warnings, actual ship
swaps, and supercruise entry/exit for at least 20–30 seconds. Compare models from
multiple angles; prototype labels are intentional. Check long-session stability
and the actual game's transition timing separately. Offline passing tests are
not a substitute for these checks. Leave the v1 rollback available until done.

## Headless checks for shield effects and recharge

`tools/smoke_shield_cycle.py` feeds simulated shield readings through the real
dashboard, with a controlled clock and headless software rendering. It checks
the collapse and restoration pixels, offline rebuild, estimated time to full,
damage interruption, saved motion preference and reduced motion. It accepts
`--root` for an installed build and `--output` for its captures.

`tools/smoke_shield_ripples.py` is strictly headless and uses SwiftShader
software rendering, fixture telemetry and a controlled clock. It never calls
the app's main/start path, opens a native window, reads the game or plays audio.
It verifies visible shader output, all six detailed hulls, stable geometry/draw
counts, unchanged hull materials, saved settings, reduced motion, stale/offline
clearing and hidden-page recovery. Results and review images stay in ignored
`runtime/shield-ripple-test/`. Use `--root` to point the same test at an installed
copy and `--output` for isolated results outside that installation.

The older `smoke_desktop.py`, `smoke_launcher.py` and `smoke_release.py` tests
**open native windows**. Do not run them without explicit permission, particularly
while a foreground game is in use. Do not reload/focus an already running app.
