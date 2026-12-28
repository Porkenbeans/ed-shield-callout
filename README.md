# ED Shield Callout

### ⬇ [Download ED-Shield-Callout (ready to run) from Releases](https://github.com/Porkenbeans/ed-shield-callout/releases/latest)

The release zip (~492 MB) has everything bundled — TTS models, libraries, HUD,
launcher. Extract the `ED-Shield-Callout` folder and run `ED-Shield-Callout.exe`.
Requires Windows 10/11 (64-bit) and Python 3.12 (64-bit).

> **Don't use the green `Code` → `Download ZIP` button on the repository page.**
> That only downloads the source code (a folder named `ed-shield-callout-main`)
> — no TTS models, no bundled libraries, no `config.json` — so it starts with
> no voice. The working download is the zip on the
> [Releases](https://github.com/Porkenbeans/ed-shield-callout/releases/latest)
> page. (If you already started the source copy, it now shows a message box
> pointing you to Releases.)

Speaks your Elite Dangerous shield percentage and warnings out loud while you
fly: **"Shields are at 90 percent"**, **"Shields are at 80 percent"**, then
every 10% step down through **"Shields are at 10 percent"**, followed by
**"Shields restored to 25 / 50 / 75 percent."** and **"Shields fully
restored."** as they regenerate. Hull damage gets its own callouts in the same
10% steps: **"Hull is at 90 percent"** down through **"Hull is at 10
percent"**.
The game only announces shields online / offline; this tool reads the live
shield and hull ratios from the game process (read-only, no injection, no
memory writes) and calls out thresholds as they cross them. An optional
click-through HUD overlay mirrors the same state on screen (shield %, MJ, hull,
armed thresholds, warning/recovery/hull toasts).

![ED Shield Callout HUD - cruising, warning toast, shields offline](hud_screenshot.png)

*The real overlay, rendered by the tool's own HUD code: cruising (amber), a
warning toast (red), and the persistent `SHIELDS OFFLINE` banner at 0%.*

**Requirements:** Windows 10/11 (64-bit) and Python 3.12 (64-bit). Everything
else - the Kokoro and Piper TTS packages, their native libraries, the TTS models,
and Pillow for the HUD - is bundled in the release zip, so there is nothing to
`pip install`. The tool runs fully offline (no network, no Microsoft voices).
(The git repository holds the source, tests and docs; the large model files and
bundled libraries live in the release zip so the repo stays small.)

Speech uses the open-source **Kokoro-82M** neural TTS engine (via
`kokoro-onnx`) with the **Bella** voice (`af_bella`), the same voice as the
[hexgrad/Kokoro-TTS](https://huggingface.co/spaces/hexgrad/Kokoro-TTS) Space.
No Microsoft voice and no network connection are involved. All 54 bundled
voices are selectable from the built-in **voice picker** (`choose_voice.bat`
or the tray menu); the open-source **Piper** engine
(`en_US-ljspeech-high`) is still available as an alternative in `config.json`.

---

## Quick start

1. Download the release zip from
   [Releases](https://github.com/Porkenbeans/ed-shield-callout/releases/latest)
   and extract it. You should have a folder named `ED-Shield-Callout` with
   `tts\kokoro\` and `tts\pylibs\` inside. (If your folder is called
   `ed-shield-callout-main` and has no `tts\kokoro`, that's the source zip -
   delete it and download the release zip instead.)
2. Launch Elite Dangerous (Odyssey 4.5.0.2 is the verified build) and load
   into your ship.
3. Double-click **`ED-Shield-Callout.exe`** in the `ED-Shield-Callout` folder
   (or your desktop **ED Shield Callout** shortcut once you have created it).
   It starts live mode under `pythonw.exe`, so **no console window opens or
   stays open** - the tool runs in the background with a shield icon in the
   system tray. **Windows hides new tray icons behind the `^` arrow** next to
   the clock: click `^` to find the shield icon and drag it onto the taskbar
   to pin it. `run_shield_callout.bat` does the same thing (it briefly flashes
   a command window while starting), and from a terminal you can run:

   ```
   python ed_shield_callout.py
   ```

   The launcher auto-locates Python 3.12, which `tts/pylibs` was installed
   for. It also works if you start it *before* the game - it waits for
   `EliteDangerous64.exe`.

4. Leave it running. It attaches read-only, locks onto your ship, baselines
   silently at your current shield level, then announces warnings and recovery
   callouts as they are crossed.
5. To stop it, right-click (or left-click) the shield icon in the system tray
   and choose **Quit ED Shield Callout** (or press `Ctrl+C` if you started it
   from a console window).

The tray menu (shown whenever live mode runs without a console, or with
`--tray`) has:

| Menu item | What it does |
|---|---|
| `Shields 88.4% - live` | Disabled status line (shows what the tool is doing). |
| **Test voice** | Speaks the first three callouts through the configured voice. |
| **Voice picker...** | Opens the voice picker in its own console; saving a new voice switches live speech on the fly (no restart). Live monitoring, the HUD and existing speech keep running while the picker is open. The switch waits for the old voice's current line and queued speech to finish (so a confirmed alert is never cut off), a failed switch keeps the previous working voice, and quitting cancels a voice worker that is still loading or stalled mid-synthesis. |
| **Move HUD...** | Makes the HUD panel draggable: drag it anywhere on screen (all monitors) with the left mouse button - the new spot is saved to `config.json` the moment you release. Right-click the panel (or the menu item, which now reads **Lock HUD position**) to lock it click-through again. |
| **Reset HUD position** | Puts the panel back at `hud.anchor` + `hud.margin_x` / `hud.margin_y` and saves. |
| **Open log file** | Opens `ed_shield_callout.log` / your `log_file` in Notepad. |
| **Quit ED Shield Callout** | Stops the tool cleanly. |

Windowless runs log to `ed_shield_callout.log` next to the script (unless
`log_file` is set in `config.json`). Only one copy of live mode can run at a
time; starting a second one shows a short message instead of doubling the
callouts. Fatal startup errors appear in a message box (and the log) instead
of vanishing silently.

The desktop shortcut is created by `create_desktop_shortcut.ps1` (it also
generates the shield icon `ed_shield_callout.ico` if missing). It targets
`ED-Shield-Callout.exe` when present, or `pythonw.exe ed_shield_callout.py`
otherwise. Re-run it if you move this folder or want the shortcut back:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\create_desktop_shortcut.ps1
```

Before flying, check the voice - or pick a new one with `choose_voice.bat`:

```
choose_voice.bat
python ed_shield_callout.py --pick-voice
python ed_shield_callout.py --test-tts
python ed_shield_callout.py --voice emma --test-tts
python ed_shield_callout.py --list-voices
python ed_shield_callout.py --simulate "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2,25*2,50*2,75*2,100*2" --speak
```

---

## Modes

| Command | What it does |
|---|---|
| `ED-Shield-Callout.exe` | No-console launcher: live mode under `pythonw.exe` with a tray icon. With a CLI flag (e.g. `--pick-voice`, `--test-tts`) it opens a console for that mode instead. |
| `run_shield_callout.bat` | No-argument launch starts live mode under `pythonw.exe` too (briefly flashes a console); with any argument it runs that console mode and pauses on error. |
| `python ed_shield_callout.py` | Live mode in the current console: attach to the game and call out shield thresholds. |
| `--diagnose` | Dump process, build SHA-256, Status.json, live StatusManager, FuelManager/DefenceSystem slots and the lock result. Run this first if live mode cannot lock. |
| `--once [--wait N]` | Wait up to N seconds (default 10) for one valid reading, print shield/hull %, exit. |
| `--simulate "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2"` | Offline state-machine test. Values are percentages; `value*N` repeats a value N times. Add `--speak` to actually play announcements. |
| `--simulate-hull "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2"` | Offline hull-alert test: comma-separated hull percentages (two polls each by default, so each level speaks). Add `--speak` to hear them. |
| `--pick-voice` | Interactive voice picker: browse by language/gender, audition voices with real callouts, save the chosen one to `config.json`. `choose_voice.bat` runs this. |
| `--voice NAME` | Use a different voice for one run without changing `config.json`. Accepts the full name (`af_heart`) or a unique suffix (`heart`, `emma`, `bella`). |
| `--test-tts` | Speak the first three configured callouts (90%, 80%, 70% by default) through the configured engine and exit. |
| `--list-voices` | List Kokoro voices in `tts/kokoro`, Piper voices in `tts/voices`, and optional legacy SAPI voices. |
| `--no-tts` | Print announcements only, no speech. |
| `--hud` / `--no-hud` | Force the HUD overlay on / off for this run (overrides `hud.enabled`). |
| `--hud-preview` | Show the HUD overlay with a ~13 s demo sequence and exit (no game or speech needed). |
| `--move-hud` | Show the HUD panel in move mode: drag it anywhere on screen, right-click the panel to save `hud.position` / `hud.x` / `hud.y` to `config.json` and exit. |
| `--tray` / `--no-tray` | Show the tray icon even in a console / suppress it. It is automatic when running without a console (`pythonw.exe`, `ED-Shield-Callout.exe`). |
| `--quiet` / `--verbose` | Less / more console output (announcements are always printed). |
| `--thresholds "90,80,70,60,50"` | Override thresholds for this run. |
| `--confirm-samples N` | Override how many consecutive polls below a threshold are required. |
| `--config PATH` | Use a specific config JSON (default: `config.json` next to the script). |
| `--log-file PATH` | Append console output to a log file. |

Exit codes: `0` success, `1` reading/lock/TTS failure, `2` bad arguments/config or game not running.

### Running without a console window

`ED-Shield-Callout.exe` is a tiny (16 KB) Windows GUI launcher whose source is
in `launcher/EDShieldCalloutLauncher.cs`. It never opens a terminal:

- **No arguments** (or only live-mode flags such as `--config`, `--voice`,
  `--tray`, `--verbose`): starts `pythonw.exe ed_shield_callout.py ...` in the
  background and exits immediately. Speech, HUD and tray icon run silently.
- **A console flag** (`--pick-voice`, `--test-tts`, `--list-voices`,
  `--diagnose`, `--once`, `--simulate`, `--simulate-hull`, `--hud-preview`, `--move-hud`,
  `--help`, `--version`): opens a console window for that mode and waits for it; the
  picker / list / test modes wait for Enter before closing so you can read
  the result, and `--move-hud` waits for Enter only when it is refused (for
  example because live mode is already running).
- It looks for Python 3.12 in this order: the `ED_SHIELD_PYTHON` environment
  variable (folder or exe path), `%LOCALAPPDATA%\Programs\Python\Python312`,
  `%ProgramFiles%\Python312`, `C:\Python312`, then `py -3.12`. If none is
  found or the exe was run straight from inside a zip, a message box explains
  what to do (and `ed_shield_callout_launcher.log` records it).
- If live mode starts windowless and speech cannot start because the bundled
  TTS files are missing (source-only download), a message box explains that
  the source copy has no models and links to the Releases page; the HUD and
  tray icon still come up.
- Rebuild it after editing the `.cs` (needs the .NET Framework 4 `csc.exe`,
  present on every Windows 10/11):

  ```bat
  launcher\build_launcher.bat
  ```

If you prefer no extra binary, `pythonw.exe ed_shield_callout.py` or the
desktop shortcut fallback do the same thing from Python.

---

## How the callouts behave

**Warnings (shields falling)** - default thresholds `90, 80, 70, 60, 50, 40, 30,
20, 10`:

| Crossing down | Spoken line |
|---|---|
| 90% | "Shields are at 90 percent" |
| 80% | "Shields are at 80 percent" |
| 70% | "Shields are at 70 percent" |
| 60% | "Shields are at 60 percent" |
| 50% | "Shields are at 50 percent" |
| 40% | "Shields are at 40 percent" |
| 30% | "Shields are at 30 percent" |
| 20% | "Shields are at 20 percent" |
| 10% | "Shields are at 10 percent" |

Reaching 0% is silent by default (the HUD still shows `SHIELDS OFFLINE`, and
the state machine records shields as down). If you want a spoken offline line,
add `0` to `thresholds` and `"0"` to `phrases`, or enable the optional
`announce_down` callout described below.

**Regeneration (shields rising)** - default recovery thresholds `25, 50, 75,
100`:

| Crossing up | Spoken line |
|---|---|
| 25% | "Shields restored to 25 percent." |
| 50% | "Shields restored to 50 percent." |
| 75% | "Shields restored to 75 percent." |
| 100% | "Shields fully restored." |

**Hull alerts (hull falling)** - default hull thresholds `90, 80, 70, 60, 50,
40, 30, 20, 10`:

| Crossing down | Spoken line |
|---|---|
| 90% | "Hull is at 90 percent" |
| 80% | "Hull is at 80 percent" |
| 70% | "Hull is at 70 percent" |
| 60% | "Hull is at 60 percent" |
| 50% | "Hull is at 50 percent" |
| 40% | "Hull is at 40 percent" |
| 30% | "Hull is at 30 percent" |
| 20% | "Hull is at 20 percent" |
| 10% | "Hull is at 10 percent" |

- **Per-threshold phrases**: `phrases` maps a percentage to a custom line
  (`{"90": "Shields are at 90 percent", ...}`); any threshold without an entry
  falls back to the `phrase` template (`"Shields are at {pct} percent"`). Same
  for `recovery_phrases` / `recovery_phrase` and `hull_phrases` / `hull_phrase`
  (default `"Hull is at {pct} percent"`; `hull_phrases` is empty by default, so
  every hull level uses that template).
- **Confirmation**: shields or hull must read at or beyond the threshold for
  `confirm_samples` consecutive polls (default 2 at 20 Hz, so ~100 ms) before
  speaking. A missing reading breaks confirmation and re-arm counts for that
  stream; the other stream keeps counting if its reading is valid.
- **Silent baseline**: when the tool locks on, or when the player ship changes
  (journal `Loadout`, `ShipyardSwap`, `Resurrect`, `Died`), thresholds already
  below the current level are NOT announced. You only hear what you cross from
  there on - for shields and hull separately. Recovery thresholds are armed
  silently only if shields start below `recovery_threshold - rearm_band` (e.g.
  locking at 60% arms "restored to 75%" and "fully restored", not 25/50). If
  hull is unreadable on the locking poll, the first valid hull reading quietly
  sets the hull baseline. A confirmed ship or session change (`Loadout`,
  `ShipyardSwap`, `Resurrect`, `Died`, entity change) also discards the old
  ship's combat callouts that have not started playing, including one still
  being synthesized. It also clears the old toast and threshold highlights
  before re-baselining. Manual/test speech is kept. Exiting the game clears the
  same before returning to searching.
- **Bursts**: if one hit crosses several thresholds at once, only the lowest
  crossed threshold is announced (e.g. 100% -> 0% says "Shields are at 10
  percent"; 95% -> 40% says "Shields are at 40 percent"). Hull works the same way
  (100% -> 40% says "Hull is at 40 percent"). On regeneration, crossing several
  recovery thresholds at once announces only the highest.
- **Hysteresis**: a warning threshold re-arms only after shields (or hull)
  recover above `threshold + rearm_band` (default `2` points), confirmed over
  `confirm_samples` consecutive polls (so one noisy spike cannot re-arm a
  warning); a recovery threshold re-arms only after shields fall below
  `threshold - rearm_band`, confirmed the same way. Loitering around a
  threshold (e.g. 80%) or bouncing 80.2 <-> 79.6 does not repeat either callout.
- **Hull alerts are warning-only and independent**: there are no "hull
  restored" callouts; repairing hull above `threshold + rearm_band` silently
  re-arms the alert (so the 80% line speaks again if you take another hit down
  to 80% later). Shield hits never consume a hull alert and vice versa. Set
  `"hull_thresholds": []` to turn hull callouts off.
- **Fast bursts**: `tts.drop_stale` (default `true`) keeps the speaker from
  falling behind during a rapid collapse. Each announcement carries a structured
  category (shields offline, critical hull, shield warning, hull warning,
  recovery, countdown, manual/test speech): a newer line replaces only older
  queued lines it supersedes, never one that is already playing. Critical
  shields-offline and critical hull alerts (hull at or below 50%) are never
  dropped by routine speech or by each other; hull warnings never erase shield
  warnings (and vice versa); a newer countdown (custom sub-10% thresholds
  without their own phrase) replaces an older queued countdown; a configured 0%
  offline line clears obsolete queued shield warnings/countdowns/recoveries;
  recovery lines never suppress pending critical warnings. Pending lines play
  highest-priority first, so the most important warning survives a busy
  speaker. The console still prints every line. Set `"drop_stale": false` to
  speak every queued line in FIFO order. All phrases are also pre-rendered into
  `tts/cache/` in the background after launch. A cached callout at the head of
  the speech queue can play while a background render is still running.
  A live voice switch waits until the old engine has
  finished its current line and drained its queue, so pending critical
  announcements are preserved and two voices never overlap. Each synthesis
  request gets a unique temporary WAV path (per engine and request) and cache
  stores use unique `.part` staging files, so an engine pre-rendering in the
  background can never overwrite or delete the other engine's uncached alert;
  final cache keys stay stable. A forced close cancels a stalled synthesis
  request (including background cache pre-rendering) promptly instead of
  waiting out the synthesis timeout, cleans up the worker/streams/temp file, and
  never caches a cancelled request; `close(drain=True)` still lets
  already-playing and queued speech finish (up to its timeout) before cancelling
  anything left over.
- **Optional shields-down callout**: `announce_down: true` still adds the old
  `down_phrase` at `<= down_epsilon` (off by default; add a `0` entry in
  `thresholds`/`phrases` if you want a spoken 0% line instead).

---

## How it finds your ship

Elite Dangerous build 4.5.0.2 (`EliteDangerous64.exe` SHA-256
`b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae`) is
verified. At startup the tool:

1. Opens `EliteDangerous64.exe` with `OpenProcess` + `ReadProcessMemory` only.
2. Hashes the exe on disk and looks up the build's verified offset profile.
   Unknown builds fail closed: it prints the SHA-256 and waits for the game to
   exit, never guessing offsets.
3. Reads the `FuelManager` component slab and scores candidates using fuel
   burn rate and the fuel match with live `StatusManager` or fresh `Status.json`.
   If a fuel hint is available, the candidate must match it. If different ships
   tie for the top score, the tool waits for an unambiguous match.
4. Uses that slot's **entity pointer** to pick the matching `DefenceSystem`
   slot, whose Cobra XOR-encoded floats give shield ratio (`+0x638`), current
   shield charge in MJ (`+0x658`, equals your max shield MJ at 100%), hull
   ratio (`+0x698`). If no FuelManager data is available and there is exactly one
   valid DefenceSystem candidate, the tool locks onto it provisionally and
   rechecks it as fuel data and other candidates become available.
5. Watches the official `Status.json` and the newest eligible `Journal.*.log`
   for ship changes, and periodically checks that the locked slots still belong
   to the player. Any mismatch drops the lock and re-locks; ship changes also
   re-baseline silently. Journal tailing is cached per file: on rotation unread
   complete lines at the end of the old journal are delivered before the new
   journal's lines (in order, once), and a partial line is never joined across
   files. The session timestamp and numeric part in the game's filename determine
   which journal is newest, so copying or touching an old log cannot hide the
   active one, including at startup.

> Note: `Status.json` and the Journal do not contain a shield percentage; the
> `DefenceSystem` memory read is what makes percentage callouts possible.

---

## Is this allowed? (FAQ)

**It reads game memory? Is that allowed?**
Elite Dangerous only announces shields online / offline. There is no shield
percentage in `Status.json`, the Journal, or any Frontier API, so the only
accurate source is the player ship's `DefenceSystem` component inside
`EliteDangerous64.exe`. This tool opens the process with `OpenProcess` and uses
`ReadProcessMemory` only.

- **Read-only:** no memory writes, no code injection, no DLL loading, no input
  synthesis or automation. It only listens to numbers and speaks / draws.
- **You fly the ship:** it never controls anything and never touches the
  network, chat, or other players.
- **Official data where possible:** ship changes are detected from the game's
  own `Status.json` and `Journal.*.log`; the memory read is used only for the
  shield / hull numbers.
- **Unofficial fan tool:** not affiliated with or endorsed by Frontier
  Developments. Elite Dangerous is a trademark of Frontier Developments plc.
  Read-only external readers sit in a long-standing grey area - use your own
  judgement.
- **Game updates:** offsets are pinned to the game exe's SHA-256 and unknown
  builds fail closed (the tool prints the hash and stops), so nothing is ever
  guessed after a patch.
- **No network, no telemetry:** open-source TTS models run locally on your CPU.

---

## Configuration (`config.json`)

```json
{
  "thresholds": [90, 80, 70, 60, 50, 40, 30, 20, 10],
  "phrases": {
    "90": "Shields are at 90 percent",
    "80": "Shields are at 80 percent",
    "70": "Shields are at 70 percent",
    "60": "Shields are at 60 percent",
    "50": "Shields are at 50 percent",
    "40": "Shields are at 40 percent",
    "30": "Shields are at 30 percent",
    "20": "Shields are at 20 percent",
    "10": "Shields are at 10 percent"
  },
  "phrase": "Shields are at {pct} percent",
  "recovery_thresholds": [25, 50, 75, 100],
  "recovery_phrase": "Shields restored to {pct} percent.",
  "recovery_phrases": {
    "100": "Shields fully restored."
  },
  "rearm_band": 2.0,
  "confirm_samples": 2,
  "poll_hz": 20.0,
  "announce_down": false,
  "down_phrase": "Shields down",
  "down_epsilon": 0.5,
  "hull_thresholds": [90, 80, 70, 60, 50, 40, 30, 20, 10],
  "hull_phrase": "Hull is at {pct} percent",
  "hull_phrases": {},
  "fuel_check_interval_s": 0.5,
  "journal_dir": "",
  "log_file": "",
  "tts": {
    "enabled": true,
    "engine": "kokoro",
    "voice": "af_bella",
    "dir": "tts",
    "rate": 0,
    "volume": 100,
    "drop_stale": true
  },
  "display": {
    "status_line": true,
    "status_interval_s": 5.0
  },
  "hud": {
    "enabled": true,
    "position": "anchor",
    "x": 0,
    "y": 0,
    "anchor": "bottom-left",
    "margin_x": 118,
    "margin_y": 300,
    "scale": 1.0,
    "opacity": 0.95,
    "show_hull": true,
    "toast_seconds": 2.5,
    "hide_when_unfocused": true
  }
}
```

| Key | Meaning |
|---|---|
| `thresholds` | Warning percentages (0..99) announced as shields fall, e.g. `[90, 80, 70, 60, 50, 40, 30, 20, 10]`. Sorted/deduped. Adding `0` makes it an explicit shields-offline trigger. |
| `phrases` | Optional map `percentage -> spoken line` for warning thresholds. May use `{pct}`. Missing entries use `phrase`. |
| `phrase` | Fallback warning template (default `"Shields are at {pct} percent"`); `{pct}` is replaced with the threshold. |
| `recovery_thresholds` | Percentages (0..100) announced as shields rise while regenerating. `[]` disables recovery callouts. |
| `recovery_phrases` | Optional map `percentage -> spoken line` for recovery thresholds. Missing entries use `recovery_phrase`. |
| `recovery_phrase` | Fallback recovery template; `{pct}` is replaced with the threshold. |
| `rearm_band` | Hysteresis band in percentage points (0..25). Shield warnings and hull alerts re-arm above `threshold + band`; recovery thresholds re-arm below `threshold - band`. `0` means re-arm immediately on the other side. |
| `confirm_samples` | Consecutive polls at or beyond a threshold before announcing (1..50), for shields and hull. |
| `poll_hz` | Memory polls per second (1..100; default 20). |
| `announce_down`, `down_phrase`, `down_epsilon` | Optional legacy "shields down" callout at <= `down_epsilon` percent (off by default; add a `0` entry in `thresholds`/`phrases` for a spoken 0% line). |
| `hull_thresholds` | Hull percentages (0..99) announced as hull falls, e.g. `[90, 80, 70, 60, 50, 40, 30, 20, 10]`. Sorted/deduped. `[]` disables hull alerts. |
| `hull_phrases` | Optional map `percentage -> spoken line` for hull alerts. May use `{pct}`. Missing entries use `hull_phrase`. Empty by default. |
| `hull_phrase` | Fallback hull alert template (default `"Hull is at {pct} percent"`); `{pct}` is replaced with the threshold. |
| `fuel_check_interval_s` | How often to re-verify the FuelManager slot against live fuel (0.1..10 s). |
| `journal_dir` | Empty = `%USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous`. |
| `log_file` | Empty = no log file; otherwise append console output there. |
| `tts.enabled` | Master switch for speech. |
| `tts.engine` | `"kokoro"` (default, open source), `"piper"` (open source alternative) or `"sapi"` (legacy Windows SAPI, opt-in). |
| `tts.voice` | Kokoro voice name from `tts/kokoro/voices-v1.0.bin`, e.g. `af_bella`; for `"piper"`, the name in `tts/voices/<voice>.onnx`; for `"sapi"`, a substring of a Windows SAPI voice name or empty for default. |
| `tts.dir` | Folder holding `kokoro/`, `voices/`, `pylibs/`, `cache/` and the `*_worker.py` scripts; relative to the script unless absolute. |
| `tts.rate` | `-10..10`; for Kokoro maps to speed `1.0 + 0.05*rate` (+2 = 1.10 faster, -2 = 0.90 slower); for Piper to length scale `1.0 - 0.05*rate`. |
| `tts.volume` | `0..100` output volume multiplier. |
| `tts.drop_stale` | `true` (default): priority-aware queue - a newer announcement replaces only older queued lines it supersedes (e.g. a newer shield warning replaces older queued warnings, a configured 0% offline line clears queued shield warnings) while critical alerts are never discarded; remaining queued lines play highest-priority first. `false`: speak every queued line in FIFO order. |
| `display.status_line`, `display.status_interval_s` | Periodic console status line (shields, hull, shield MJ, ShieldsUp, fuel, armed warning thresholds, armed recovery thresholds). The tray status icon still refreshes on `status_interval_s` when `status_line` is `false`. |
| `hud.enabled` | Show the on-screen HUD overlay (default `true`; Windows only, Pillow is bundled). |
| `hud.position` | `"anchor"` (default: place it with `hud.anchor` + margins) or `"free"` (place it at the exact `hud.x` / `hud.y` pixel saved by dragging). |
| `hud.x`, `hud.y` | Top-left pixel of the panel when `hud.position` is `"free"` (default 0). May be negative for monitors left of / above the primary; the panel is always clamped inside the virtual desktop (all monitors). |
| `hud.anchor` | Screen corner: `bottom-left` (default), `top-left`, `bottom-right`, `top-right` (used when `hud.position` is `"anchor"`). |
| `hud.margin_x`, `hud.margin_y` | Distance in pixels from the chosen corner (default 118 / 300, which sits above the native shield rings at 1080p-1440p). |
| `hud.scale` | Size multiplier 0.5..3.0 (default 1.0). |
| `hud.opacity` | Overall opacity 0.1..1.0 (default 0.95). |
| `hud.show_hull` | Show the hull bar/percentage row (default `true`). |
| `hud.toast_seconds` | How long warning/recovery toasts stay on screen (0.5..15 s, default 2.5). |
| `hud.hide_when_unfocused` | Hide the overlay unless Elite Dangerous is the foreground window (default `true`; set `false` to keep it visible over other windows). |

---

## HUD overlay

When `hud.enabled` is true (the default) the tool draws a small click-through,
always-on-top panel near the bottom-left of the screen, above the native shield
rings. It is a separate layered window (`WS_EX_LAYERED | WS_EX_TRANSPARENT |
WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`) rendered with Pillow; it never injects
into the game, never takes focus and never intercepts clicks.

- **Searching** (game not running / not locked yet): dim panel with
  `SEARCHING FOR SHIP` and `WAITING for Elite Dangerous`.
- **Cruising:** big live shield %, current / max MJ, segmented shield bar with
  tick marks at the configured warning thresholds at or above 10% (the
  `90 / 80 / 70 / 60 / 50 / 40 / 30 / 20 / 10` deciles by default), hull bar
  with tick marks at every `hull_thresholds` level (the same 10% steps by
  default), and the `ARMED` / `RESTORE` threshold lists from the state machine.
- **Warning levels (<= 25% or shields offline):** the panel turns red; the
  crossed threshold tick lights up red.
- **Hull alerts:** a hull warning is spoken in the same voice and shown as a
  red toast labelled `HULL WARNING`. The triggered hull tick lights up and
  extends past the bar in red, the hull bar and percentage turn red, and stay
  red until hull is repaired past `threshold + rearm_band` and the repair is
  confirmed over `confirm_samples` polls (so a single noisy spike does not
  clear the highlight; you can see at a glance that hull is still in the
  danger band). Shield ticks are never lit by a hull alert.
- **Toasts:** every spoken line also appears as a banner above the panel for
  `toast_seconds` - red for shield and hull warnings (`SHIELD WARNING` /
  `HULL WARNING`), cyan for recovery (`SHIELD RECOVERY`) - with a progress
  strip. When announcements overlap, the toast for the most important warning
  stays up (shields offline > critical hull at or below 50% > shield warning >
  hull warning > recovery > countdown), so a later routine line cannot hide a
  critical alert.
  Threshold highlights (shield tick, hull tick/red hull bar) update
  independently of which toast wins the banner: an offline toast does not hide
  a crossed hull tick, and vice versa. A ship/session change clears the toast
  and highlights before the fresh baseline is drawn. At 0% the panel turns red
  and a persistent `SHIELDS OFFLINE` banner stays up while shields are down (if
  threshold `0` is in `thresholds`, its toast plays first and the banner
  follows).
- **Offline / no signal:** `OFFLINE` indicator and `0.0%` when shields are
  down. In live mode the top-right label shows the configured poll rate
  (`LIVE · 20 Hz`, or e.g. `LIVE · 10 Hz` when `poll_hz` is 10).
- **Stale telemetry:** if memory reads fail briefly (one or two polls), the
  last reading stays up without flicker, while missing samples immediately break
  in-progress threshold confirmations for the affected stream. If no shield reading
  arrives for about a second at the default 20 Hz (scaled for slower
  `poll_hz`, minimum 1 s), the panel switches to the `SEARCHING FOR SHIP`
  state and the tray status says `Waiting for fresh ship telemetry`; old
  values are never shown as live and are never treated as 0%. The same reset
  happens when the loop stalls long enough between two valid readings: pending
  confirmations are cleared and the log notes `Telemetry gap ...`, while
  confirmed armed thresholds for the same ship stay put and the HUD does not
  switch to searching. When valid readings return, live updates resume
  automatically and the log reports the recovery; a ship change during the gap
  is re-baselined silently. The tray status keeps refreshing on
  `status_interval_s` even when `display.status_line` is off.

By default (`hud.hide_when_unfocused: true`) the overlay only shows while
Elite Dangerous is the foreground window and hides as soon as you alt-tab or
click another window; set it to `false` if you want it to stay visible over
other apps. The overlay only composites over **Borderless / Windowed** Elite
Dangerous; exclusive fullscreen bypasses desktop composition, so switch to
borderless if you don't see it. Try it without launching the game:

```
python ed_shield_callout.py --hud-preview
```

### Moving the HUD anywhere on screen

The panel can sit anywhere - on every monitor, not just the primary. Two ways:

1. **Drag it live:** right-click the tray shield icon → **Move HUD...**. The
   panel gets a cyan dashed outline and a `DRAG TO MOVE · RIGHT-CLICK TO LOCK`
   footer, stops being click-through, and grabs the mouse pointer (the game
   keeps focus - the tool never activates). Drag it anywhere with the left
   mouse button; the spot is saved to `config.json` on release
   (`"position": "free"`, `"x"`, `"y"`). **Right-click the panel** (or pick
   **Lock HUD position** in the tray menu) to lock it click-through again.
2. **Without the live loop:** run `--move-hud` (e.g.
   `ED-Shield-Callout.exe --move-hud`). The panel appears in move mode at its
   current spot; drag it, then right-click the panel to save and exit. If live
   mode is already running, use the tray menu instead (you'll get a message
   saying so).

The position survives restarts and screen changes: the panel is always clamped
so the whole panel stays visible on the virtual desktop. **Reset HUD position**
in the tray menu (or set `"position": "anchor"`) snaps it back to
`hud.anchor` + `hud.margin_x` / `hud.margin_y`.

Pillow is bundled in `tts/pylibs`; if it is ever unavailable the tool logs a
warning and keeps running voice-only. `--no-hud` disables the overlay for a
run.

---

## Speech engine (Kokoro, open source)

Everything lives in `tts/` next to the script:

```
tts/
  kokoro_worker.py         persistent Kokoro synthesis worker (loads the model once)
  piper_worker.py          persistent Piper synthesis worker (alternative engine)
  pylibs/                  kokoro-onnx 0.6.1, piper-tts 1.9.2, onnxruntime, numpy, Pillow, ...
  kokoro/
    kokoro-v1.0.onnx       Kokoro-82M model (~325 MB)
    voices-v1.0.bin        54 voice embeddings (~28 MB)
  voices/
    en_US-ljspeech-high.onnx          Piper alternative voice
    en_US-ljspeech-high.onnx.json
```

- **Engine**: [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache-2.0)
  via [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (MIT), running
  fully offline on your CPU. It is installed only into `tts/pylibs` and loaded
  by the worker process, so your system Python stays clean. Text-to-phoneme
  conversion uses `phonemizer` + `espeak-ng` (bundled via `espeakng-loader`).
- **Voice**: `af_bella` - "Bella", US English female, the same voice as the
  [hexgrad/Kokoro-TTS](https://huggingface.co/spaces/hexgrad/Kokoro-TTS) Space.
  24 kHz output. `--list-voices` prints all 54 bundled voices grouped by
  language and gender (`af_*` American female, `bf_*` British female,
  `ef_*`/`ff_*`/`hf_*`/`if_*`/`jf_*`/`pf_*`/`zf_*` Spanish, French, Hindi,
  Italian, Japanese, Portuguese and Mandarin, ...), and the voice picker
  auditions them.
- **How it runs**: `ed_shield_callout.py` starts one worker process at launch
  (~1.5-2 s model load). Each announcement is synthesized to a temporary WAV in
  `%TEMP%\ed_shield_callout_tts` (a distinct filename per engine and request)
  and played via Windows `winsound`, then the temp file is deleted.
  Announcements are handled on a background thread so memory polling never
  stalls; synthesis takes roughly 1.5-2 s per sentence on a typical CPU. On
  quit, speech already playing and queued drains for up to 8 s; any stalled
  synthesis or background pre-render left at that point is cancelled promptly
  and its worker process is terminated.
- **Pre-render cache**: every configured callout (shield warnings + hull alerts
  + recovery lines) is synthesized once in the background after launch and
  stored in `tts/cache/` keyed by engine, voice, speed, volume and text. On the
  first run that takes roughly 40-58 s for the 22 default phrases (9 shield
  warnings + 9 hull alerts + 4 recovery lines); after that
  they are loaded straight from disk and playback starts instantly with no
  synthesis delay.
   Live announcements are selected before the next background render; cached
   callouts at the head of the queue can play during one already in progress.
  Cache files are written through unique `.part` staging names and atomically
  renamed, so concurrent/background renders of the same phrase cannot collide.
  Deleting `tts/cache/` is safe - it rebuilds itself.
- **Fast bursts**: a single hit can cross several warning levels at once (e.g.
  100% down to 0%). `tts.drop_stale` (default `true`) keeps the speaker
  current with a priority-aware queue (see **How the callouts behave**): obsolete
  queued warning lines are replaced, critical shields-offline and critical hull
  alerts are never dropped by routine speech, the line already playing is never
  cut off, and the console still prints every triggered line.
- **Rate**: `tts.rate` maps to Kokoro's `speed` (`1.0 + 0.05*rate`, clamped to
  `0.6..1.6`).

### Changing the voice

All 54 Kokoro voices are already bundled in `voices-v1.0.bin`; no download
needed. The easiest way is the **voice picker**:

```bat
choose_voice.bat
```

or, from a terminal / the no-console launcher:

```
python ed_shield_callout.py --pick-voice
ED-Shield-Callout.exe --pick-voice
```

The picker groups voices by language and gender, plus any Piper voices you
have installed. Pick a group number (or type a voice name like `bella` or
`emma` straight at the main menu), and it speaks real callouts in that voice
("Shields are at 90 percent. Shields are at 80 percent. Shields are at 70
percent." - or the same line in Spanish/French/Hindi/Italian/Japanese/
Portuguese/Mandarin for those voices). Controls while auditioning:

| Key | Action |
|---|---|
| `Enter` | Save this voice as your voice and exit. |
| `r` | Replay the current voice. |
| `n` | Audition the next voice in the group. |
| a number or name | Jump to that voice and audition it. |
| `b` | Back to the group list (or back to the menu). |
| `q` | Quit without saving. |

At the main menu, `p` previews your current voice and `q` quits. Saving writes
only `tts.voice` and `tts.engine` into `config.json` (every other key and the
rest of the file's formatting are preserved when possible; a missing config is
created from the defaults). Voice and HUD-position saves to the same config
are synchronized, so both edits survive if the HUD is moved while a voice is
saved. If you opened the picker from the tray icon, live speech
switches to the new voice as soon as you save - no restart, and the callout
cache pre-renders for the new voice in the background. The picker runs in its
own console without blocking the live loop: shield/hull monitoring, HUD
updates, announcements through the current voice and tray actions all keep
working while it is open. A second picker is refused while one is open; after
it closes with a saved change, the replacement engine is initialized in the
background and swapped in only once ready (if it fails, the previous working
voice stays active). Quitting terminates an open picker. Kokoro voices are
auditioned in one resident worker (hot-swapped voice style), so browsing is
fast after the first model load. Audition files go to a temporary subfolder of
`tts/cache/` that is deleted on exit.

Other ways to pick a voice:

- **One-run override:** `python ed_shield_callout.py --voice emma` (or
  `--voice bf_emma`, `--voice heart`). Works for live mode, `--test-tts`,
  `--simulate`, etc. and does not touch `config.json`. If the name belongs to
  an installed Piper voice, the engine is switched for that run too.
- **Manually:** run `python ed_shield_callout.py --list-voices`, set
  `"voice"` (and `"engine"` if needed) in `config.json`, then verify with
  `--test-tts`.

The G2P language is chosen automatically from the voice prefix (`af_`/`am_` ->
`en-us`, `bf_`/`bm_` -> `en-gb`, `ef_`/`em_` -> `es`, `ff_` -> `fr-fr`,
`hf_`/`hm_` -> `hi`, `if_`/`im_` -> `it`, `jf_`/`jm_` -> `ja`, `pf_`/`pm_` ->
`pt-br`, `zf_`/`zm_` -> `cmn`). Legacy SAPI voices are left out of the picker;
set `"engine": "sapi"` in `config.json` if you want one.

### Reinstalling Kokoro from scratch (source checkout)

The release zip already contains `tts/pylibs`, `tts/kokoro` and `tts/voices`.
If you cloned the git repository (which keeps those large binaries out), run
this once from the repo root to populate them; `piper-tts==1.9.2` is optional
(only for the Piper alternative) and a 64-bit Python 3.12 is required:

```powershell
New-Item -ItemType Directory -Force -Path tts\pylibs, tts\kokoro | Out-Null
python -m pip install --target tts\pylibs kokoro-onnx==0.6.1 pillow
curl.exe -sSL -o tts\kokoro\kokoro-v1.0.onnx "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx"
curl.exe -sSL -o tts\kokoro\voices-v1.0.bin "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin"
```

### Alternative: Piper engine (open source)

Set `"engine": "piper"` in `tts` to use the lighter Piper engine instead:
`"voice"` is a name in `tts/voices` (default `en_US-ljspeech-high`, US English
female, LJSpeech dataset - public domain). Browse the
[Piper voices list](https://huggingface.co/rhasspy/piper-voices) and install
another one with:

```powershell
$env:PYTHONPATH = (Resolve-Path tts\pylibs)
python -m piper.download_voices --download-dir tts\voices en_US-amy-medium
```

Piper loads faster (~1.5 s) and synthesizes faster (~0.8-1.0 s per short line).

### Legacy SAPI engine (optional)

Set `"engine": "sapi"` in `tts` if you ever want Windows SAPI instead; set
`tts.voice` to a substring of an installed SAPI voice (e.g. `"Zira"`) or `""`
for the system default. It is not used by default.

---

## Troubleshooting

- **No voice at all / log says `Kokoro model not found`**: you are almost
  certainly running the source download (folder `ed-shield-callout-main` from
  the green `Code` → `Download ZIP` button) instead of the release zip. The
  windowless launcher now shows a message box explaining this and linking to
  the Releases page; grab `ED-Shield-Callout-<version>.zip` from
  [Releases](https://github.com/Porkenbeans/ed-shield-callout/releases/latest)
  and run the exe from that extracted folder.
- **`--test-tts` says Speech FAILED**: run `--list-voices` to confirm the
  engine's files exist (`tts/kokoro/kokoro-v1.0.onnx` + `voices-v1.0.bin` for
  `"kokoro"`, or `tts/voices/<voice>.onnx` + `.json` for `"piper"`); check that
  the chosen `tts.voice` is in the list; check `tts.dir` in `config.json`; make
  sure Windows has a working audio output device and that the volume isn't
  muted (`tts.volume`). Check `%TEMP%\ed_shield_callout_tts` can be written.
  The first Kokoro call after launch takes a couple of seconds; the worker
  timeout is 90 s for model load.
- **Live mode says "Waiting for EliteDangerous64.exe to start..."**: launch the
  game; the tool polls every few seconds. Make sure you run the 64-bit
  Odyssey client.
- **Unsupported build**: the message includes the exe SHA-256. Game updates
  change offsets; a new verified profile is needed (see below). The tool
  refuses to guess, on purpose.
- **"Waiting to lock" in live mode or `--once` times out**: run `--diagnose`
  while loaded in your ship (not the main menu, not on foot). It prints
  whether the FuelManager/DefenceSystem slabs are readable, how many
  candidates were found, each candidate's fuel/shield values, and the lock
  result. Share that output to get it fixed.
- **HUD overlay not visible**: it only shows while Elite Dangerous is the
  foreground window (`"hide_when_unfocused": false` pins it over other apps),
  and it only composites over Borderless / Windowed Elite - exclusive
  fullscreen bypasses desktop composition. Run `--hud-preview` to test it
  without the game.
- **No callouts but status line shows shields**: shields may be at or above 90%
  still (or above the highest armed threshold), or
  the threshold was already crossed before locking / after a ship change. The
  status line shows `armed: ...` so you can see which thresholds will speak
  next. Use `--simulate` to verify the state machine independently of the game.
- **HUD flickers to `SEARCHING FOR SHIP` and back / tray says "Waiting for
  fresh ship telemetry"**: memory reads were missing for about a second
  (`max(1 s, 3 / poll_hz)`), for example while loading a screen, in the main
  menu or during a temporary read failure. This is deliberate - stale values
  are no longer shown as live. The log reports `Telemetry recovered...` as
  soon as valid readings return; a couple of missed polls do not cause any
  flicker. Also check the status line / `--verbose` log for lock messages.
- **Announcement is cut off when you exit**: `Ctrl+C` / tray **Quit** drains
  the speech queue for up to 8 seconds on shutdown; after that, any stalled
  synthesis or background pre-render is cancelled promptly instead of waiting
  for the worker's synthesis timeout.
- **Nothing seems to happen after double-clicking `ED-Shield-Callout.exe`**:
  that's expected - it has no window. Look for the shield icon in the system
  tray (click the `^` overflow arrow if Windows hides it), and check
  `ed_shield_callout.log` next to the script. Add `--log-file my.log` or run
  `python ed_shield_callout.py --verbose` in a console to watch live output.
  If Python 3.12 is not found, a message box says so and the details are in
  `ed_shield_callout_launcher.log`.
- **"ED Shield Callout is already running"**: live mode is single-instance;
  use the tray icon of the copy that is already running (test voice / voice
  picker / log / quit) instead of starting a second copy.
- **Voice picker: "unknown voice" or "is ambiguous"**: `--voice` accepts a
  full name (`bf_emma`) or a unique suffix (`emma`). If two languages share a
  suffix (e.g. `dora` exists as `ef_dora` and `pf_dora`), type the full name
  with its prefix. Inside the picker, pick by group number instead.
- **Voice picker says it needs a console**: start it with `choose_voice.bat`,
  `ED-Shield-Callout.exe --pick-voice`, or from a terminal, not via
  `pythonw.exe` directly.

---

## Tests (no game required)

```powershell
python -B -m unittest -v test_ed_shield_callout test_stability_1_5_5 test_callout_followup test_callout_edge_cases
python ed_shield_callout.py --simulate "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2,0*2,25*2,50*2,75*2,100*2" --no-tts
python ed_shield_callout.py --simulate-hull "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2" --no-tts
```

Together the four unit-test files contain **218 offline tests**: 104 in
`test_ed_shield_callout.py`, 94 in `test_stability_1_5_5.py`, 11 in
`test_callout_followup.py` and 9 in `test_callout_edge_cases.py`.

`test_stability_1_5_5.py` is the v1.5.5 stability/reliability regression suite
(94 tests): failed StatusManager reads (MemoryReadError) without a crash and
with cache reacquisition, priority-aware speech queue with a busy worker
(simultaneous low-shields warning + hull warning, rapid 90..10 decile cascade,
burst to 0%, hull 100->10, recovery during pending critical hull warnings),
single-sample rearm rejection for shields/hull/recovery/shields-down, telemetry freshness
(1-2 missed polls tolerated, 30 s gap -> HUD/tray leave live, auto recovery,
long stall between two valid readings only clears pending confirmations, ship
change re-baseline), non-blocking voice picker with a 30 s simulated session
while monitoring/HUD/announcements/tray keep running, direct VoicePickerProcess
/ SpeechEngineLoader tests, journal caching (append/rotation/truncation/
replacement; old complete tail delivered before the new header and partial
lines never joined across files; archived journals excluded from newest-
candidate selection even when touched newer, skipped instead of replayed when
the active journal disappears, repeated scans stay quiet, normal rotation still
delivers the old tail first, and a recreated active or genuinely newer journal
is still picked up from its start without needing another write), HUD
poll-rate label, toast priority and independent threshold highlights,
config backwards compatibility and clean shutdown. Follow-up regressions cover a
deferred voice switch that preserves a busy speaker's current and queued
critical lines until it drains (and keeps the working engine if the new one
fails), clearing queued combat speech/toasts/highlights on ship, journal-session
and game-exit changes while preserving manual speech, tray status refresh with
`display.status_line` false, prompt cancellation of Kokoro and SAPI worker
startup, unique temporary WAV paths per engine/request, unique concurrent
cache `.part` staging files, forced-close cancellation of stalled speech/SAPI/
cache-pre-render synthesis without caching or leaving temp files, and
normal draining of playing/queued speech on `close(drain=True)`.

`test_callout_followup.py` adds simulated live-loop checks including independent
shield and hull confirmation across missed readings, switching voices while a
low-shields warning is queued, rotation ordering, and cancelling a worker that
never becomes ready. `test_callout_edge_cases.py` covers journal ordering with
modified timestamps, cached critical alerts during background synthesis,
discarding old alerts before playback, cleaning up cancelled WAVs, and saving
a voice and HUD position concurrently from separate processes.

The 104 unit tests in `test_ed_shield_callout.py` cover the Cobra XOR-float decoder, fuel/defence/status
parsers, the threshold state machine (baseline, confirmation, burst crossing,
hysteresis, optional shields-down, per-threshold warning phrases, the default
90/80/70/60/50/40/30/20/10 decile warnings and their hysteresis, burst to the
lowest crossed threshold (10% when falling to 0%), custom 9..1/0 countdown
thresholds, and the 25%/50%/75%/100% recovery callouts with their own hysteresis,
plus hull alerts: the 90/80/70/60/50/40/30/20/10 cascade using "Hull is at N
percent", lowest-crossed-only bursts, confirmation, hysteresis and repair
re-arm, silent
mid-fight baseline, missing-hull baseline on the first valid reading,
independent shield/hull armed state, custom hull phrases and disabling, and
`--simulate-hull`), the memory reader with a synthetic game memory image (NPC vs player
disambiguation, tied fuel matches, moving StatusManager slot, vtable corruption
relock, entity change relock, provisional fallback revalidation, slab size limit,
lock-problem log throttling), Status.json/journal tailing, config validation (including the
`hud` block and the new `position` / `x` / `y` keys and the hull keys,
non-finite number rejection and HUD CLI flags), HUD frame rendering (including
the move-mode hint frame, hull ticks and `HULL WARNING` toasts) and state
transitions, anchored/free HUD position helpers and
clamping across monitors, HUD position persistence (`save_hud_position_to_config`
preserving other keys, old configs without the new keys, reset to anchor),
the move-mode API, TTS engine selection (Kokoro default, Piper
alternative, SAPI opt-in, rate mapping, voice listing), the voice picker
(catalog grouping, suffix matching/ambiguity, localized audition lines,
per-request `voice`/`lang` worker protocol, `--voice` one-run override,
atomic `config.json` save preserving other keys, scripted picker sessions),
copyright/license notices (`--version` output, `NOTICE`, source headers),
missing-bundle detection and the wrong-download help text, and the TTS queue
(drop-stale replacement, pre-render priority, WAV cache reuse, cache key
separation by voice/speed).

---

## Game updates (new offset profile)

Offsets are keyed by the SHA-256 of `EliteDangerous64.exe` in
`BUILD_PROFILES` inside `ed_shield_callout.py`. A game patch changes the exe
hash and likely pool/vtable/field offsets, so the tool will report the new
SHA-256 and stop. To add support, obtain the verified offsets for that build
(e.g. from the EliteDangerousAccess project's verified build profiles) and add
a `BuildProfile` entry with the new build id, pool RVAs, vtable RVAs and
StatusManager layout. Verify with `--diagnose` in game.

---

## License, credit and forks

**Copyright (C) 2026 Porkenbeans** - https://github.com/Porkenbeans/ed-shield-callout

This project is licensed under the **GNU General Public License v3.0 or later**
(GPL-3.0-or-later) - see [`LICENSE`](LICENSE). The GPL is required because the
memory layout is derived from EliteDangerousAccess (GPL-3.0-or-later) and the
bundled Piper TTS package is GPL-3.0. Every source file carries the copyright
and `SPDX-License-Identifier: GPL-3.0-or-later` header, and `--version` prints
the copyright and license too.

`NOTICE` adds the terms allowed by GPLv3 section 7(e)-(f) for the original
work: any copy or modified version you distribute must **keep the copyright
notices, the SPDX headers, `NOTICE`, `LICENSE` and the project URL**, and
modified versions must be **clearly marked as modified** and not presented as
the original ED Shield Callout. The "ED Shield Callout" name, the shield icon
(`ed_shield_callout.ico`) and the project URL are reserved - the GPL grants no
right to use them to brand a fork or to suggest it is official.

What that means in plain English:

- **You may** study the code, run it, share the release zip unchanged, and
  fork or modify it - as long as the fork stays under GPL-3.0-or-later, keeps
  the copyright/license/NOTICE/URL intact, marks its changes, and publishes
  its source under the same license.
- **You may not** copy code, text, screenshots or the icon into a project that
  drops the GPL license or the credit, relabel it as your own, sell it without
  the corresponding GPL source, or present a modified version as the official
  ED Shield Callout. Those are license violations (and copyright infringement),
  and are reportable: send a DMCA takedown to the host (GitHub's DMCA form
  takes the link to this repository and the infringing one) and/or report
  impersonation/trademark misuse to GitHub. The old release tags and commit
  history here are the evidence trail.
- **Ideas are not copyrightable.** Someone who independently writes their own
  shield callout from scratch - without copying this code, docs, icon or
  audio - is not infringing; no license can stop that. What is protected is
  this project's code, texts, assets and branding, and the GPL requires
  anyone who builds on it to keep it open and keep the credit.

The launcher source (`launcher/EDShieldCalloutLauncher.cs`) and the prebuilt
`ED-Shield-Callout.exe` are part of the same project and carry the same
license and copyright.

---

## Credits and licenses

- Memory layout and decoding approach derived from
  [EliteDangerousAccess](https://github.com/EliteDangerousAccess/EliteDangerousAccess)
  (GPL-3.0-or-later). This tool is an independent read-only implementation.
- [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) by hexgrad
  (Apache-2.0) via [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx)
  (MIT, `kokoro-onnx` 0.6.1); `onnxruntime`, `numpy`, `phonemizer`, and
  `espeakng-loader`/`espeak-ng` are installed locally under `tts/pylibs` with
  their own licenses. Voices are the bundled `voices-v1.0.bin` set; `af_bella`
  is the "Bella" voice from the hexgrad/Kokoro-TTS Space.
- [Pillow](https://python-pillow.org/) 13.0.0 (MIT-CMU / HPND license) is
  bundled in `tts/pylibs` for the HUD overlay.
- [Piper](https://github.com/OHF-Voice/piper1-gpl) TTS (`piper-tts` 1.9.2,
  GPL-3.0) is kept as an alternative engine. Voice `en_US-ljspeech-high` was
  trained on the LJSpeech dataset (public domain,
  https://keithito.com/LJ-Speech-Dataset/); model card:
  https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/ljspeech/high/MODEL_CARD
- Elite Dangerous is a trademark of Frontier Developments plc. This is an
  unofficial fan tool, not affiliated with Frontier.
