# Testing ED Shield Callout

Four layers, cheapest first. Layers 1-3 work right now without Elite running;
layer 4 is the real end-to-end check in game.

## 1. Unit tests (no game, no audio)

```powershell
python -B -m unittest -v test_ed_shield_callout test_stability_1_5_5 test_callout_followup test_callout_edge_cases
```

Expected: `OK` - 218 tests total: 104 tests in `test_ed_shield_callout.py`,
94 v1.5.5 stability/reliability regressions in `test_stability_1_5_5.py`,
11 follow-up regressions in `test_callout_followup.py`, and 9 edge-case
regressions in `test_callout_edge_cases.py` (failed StatusManager reads,
priority speech queue under a busy worker, simultaneous low-shields warning +
critical hull retention, rapid 90..10 decile cascade replacement, single-sample rearm rejection,
telemetry freshness/stale/recovery and long-stall gap handling in a simulated
live loop, non-blocking voice picker, deferred voice switching and worker-startup
cancellation, journal caching/rotation ordering, archived-journal candidate
exclusion and archive-skip handling, HUD poll-rate label, toast priority with
independent threshold highlights, ship/session/game exit clearing of old-ship
alerts and queued speech, tray refresh with `status_line` off, unique temporary
WAV/`.part` paths across overlapping engines and requests, forced-close
cancellation of stalled synthesis without caching or leftover temp files, normal
drain when requested, config compatibility, clean shutdown). The v1.5.7
regressions also cover ambiguous fuel matches and provisional lock revalidation,
missed shield/hull samples, journal ordering by filename despite copied archive
timestamps, cached alerts during active rendering, old-ship alerts in preparation,
and overlapping voice/HUD saves in separate processes.

The 104 tests cover the Cobra XOR-float codec, fuel/defence/
StatusManager parsers, the threshold state machine (baseline, confirm samples,
burst crossing, hysteresis, shields-down, per-threshold warning phrases,
default 90/80/70/60/50/40/30/20/10 decile shield warnings and their hysteresis,
burst to the lowest crossed level (10% when falling to 0%), custom 9..1/0
countdown thresholds, and the 25%/50%/75%/100% recovery callouts and their
hysteresis, plus hull alerts: the 90/80/70/60/50/40/30/20/10 cascade using
"Hull is at N percent", burst lowest-only,
confirmation, hysteresis and repair re-arm, silent/missing-ratio baseline,
independent shield/hull state, custom phrases/disable and `--simulate-hull`),
the memory reader against a synthetic image of the 4.5.0.2
layout (NPC vs player selection, moving status slot, vtable corruption relock,
entity change relock, sole-candidate fallback, slab size limit, lock-problem
log throttling), Status.json/journal tailing, config validation (including the
`hud` block with `position` / `x` / `y`, the hull keys, non-finite number
rejection and `--hud` / `--no-hud` / `--hud-preview` / `--move-hud` /
`--simulate-hull` flags), HUD frame
rendering (normal, hull warning/hot tick and move-hint frames) and state transitions, anchored/free
HUD position helpers with multi-monitor clamping, HUD position persistence
(other keys preserved, old configs upgraded, reset to anchor), the move-mode
API, TTS engine selection (Kokoro default, Piper alternative, SAPI opt-in),
the voice picker (catalog grouping, suffix resolution and ambiguity, localized
audition lines, `voice`/`lang` in the worker request payload, `--voice`
one-run override, config save that preserves other keys / creates a default
config, scripted picker sessions for save/next/quit/preview), the
copyright/license notices (`--version` output, `NOTICE` text, copyright + SPDX
headers on every source file), detection of missing bundled TTS files with the
"wrong download" help text, and the TTS queue/cache (drop-stale replacement,
pre-render priority, WAV cache reuse, cache key separation).

## 2. State machine dry run (no game, no audio)

```powershell
python ed_shield_callout.py --simulate "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2,0*2,25*2,50*2,75*2,100*2" --no-tts
```

Expected `>>> SPEAK:` lines exactly:

| step | input | expected |
|---|---|---|
| 1 | 100 | `baseline (armed: 90, 80, 70, 60, 50, 40, 30, 20, 10)` |
| 3 | 89 | `"Shields are at 90 percent"` |
| 5 | 79 | `"Shields are at 80 percent"` |
| 7 | 69 | `"Shields are at 70 percent"` |
| 9 | 59 | `"Shields are at 60 percent"` |
| 11 | 49 | `"Shields are at 50 percent"` |
| 13 | 39 | `"Shields are at 40 percent"` |
| 15 | 29 | `"Shields are at 30 percent"` |
| 17 | 19 | `"Shields are at 20 percent"` |
| 19 | 9 | `"Shields are at 10 percent"` |
| 20-21 | 0 | (silent by default; no 0% threshold configured) |
| 23 | 25.0 | `"Shields restored to 25 percent."` |
| 25 | 50.0 | `"Shields restored to 50 percent."` |
| 27 | 75.0 | `"Shields restored to 75 percent."` |
| 29 | 100.0 | `"Shields fully restored."` |

Useful extra checks: `--thresholds 90,80,50,10` (thresholds without phrase
entries fall back to `"Shields are at {pct} percent"`), `--confirm-samples 1`
(speaks on the first sample), a config with `"recovery_thresholds": []` to
confirm recovery callouts are silent, and a config with `0` added to
`thresholds` and `"0": "Shields offline. Take evasive maneuvers."` in `phrases`
(or `"announce_down": true`) to confirm an explicit 0% line and its queue
cleanup.

Hull alerts dry run:

```powershell
python ed_shield_callout.py --simulate-hull "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2" --no-tts
```

Expected `>>> SPEAK:` lines exactly:

| step | input | expected |
|---|---|---|
| 1 | 100 | `baseline (armed: 90, 80, 70, 60, 50, 40, 30, 20, 10)` |
| 3 | 89 | `"Hull is at 90 percent"` |
| 5 | 79 | `"Hull is at 80 percent"` |
| 7 | 69 | `"Hull is at 70 percent"` |
| 9 | 59 | `"Hull is at 60 percent"` |
| 11 | 49 | `"Hull is at 50 percent"` |
| 13 | 39 | `"Hull is at 40 percent"` |
| 15 | 29 | `"Hull is at 30 percent"` |
| 17 | 19 | `"Hull is at 20 percent"` |
| 19 | 9 | `"Hull is at 10 percent"` |

Extra hull checks: `--simulate-hull "100,49*2"` announces only `"Hull is at 50
percent"` (burst rule); a config with
`"hull_thresholds": []` prints the `hull callouts are disabled` header and
stays silent; `"hull_phrase"` / `"hull_phrases"` overrides change the lines.

## 2b. HUD overlay preview (no game, no audio)

```powershell
python ed_shield_callout.py --hud-preview
```

A click-through panel appears near the bottom-left for about 13 seconds and
walks through the demo sequences (shields 100 -> 88 -> 74 -> 62 -> 49 -> 38 ->
24 -> 18 -> 9 -> 4 -> 0 -> 12 -> 25 -> 50 -> 75 -> 100; hull 100 -> 90 -> 74 ->
70 -> 50 -> 48 -> 24 -> 22 -> 10 -> 9 -> 5 -> 4 -> 40 -> 80 -> 100), showing
amber cruising, red shield warning toasts, a red `HULL WARNING` toast at each
crossed hull level (e.g. `Hull is at 50 percent`) with the hull bar turning red
and the triggered hull tick lit, the `SHIELDS OFFLINE` banner at 0%, and cyan
recovery toasts. It should never steal focus
or block clicks. `--hud-preview --no-hud` is rejected by design
(`--hud-preview` forces the HUD on). In live mode the panel shows `SEARCHING
FOR SHIP` until the game locks, then live values.

## 2c. Moving the HUD (no game)

Standalone move mode:

```powershell
python ed_shield_callout.py --move-hud --config "$env:TEMP\esc_move_test.json"
```

- The panel appears at its current spot (bottom-left by default) with a cyan
  dashed outline and the footer replaced by `DRAG TO MOVE · RIGHT-CLICK TO LOCK`.
- Left-drag the panel: it follows the cursor (four-arrow cursor), can cross on
  to any monitor, and stops fully on-screen at the desktop edges. Releasing
  prints `HUD position saved: x=... y=... -> <config path>` and the config file
  gets `"position": "free"`, `"x"`, `"y"` under `hud` (other keys/formatting
  untouched).
- Right-click the panel: the highlight disappears, click-through is restored,
  and `--move-hud` exits `0` (the console closes).
- Run it again with the same config: the panel starts at the saved position.
- `--move-hud` while live mode is already running prints `ED Shield Callout is
  already running. Right-click the tray shield icon and choose 'Move HUD...'...`
  and exits `2` (use the tray menu instead). Started through
  `ED-Shield-Callout.exe --move-hud`, it waits for Enter before the console
  closes so the message can be read.

Live mode (tray icon):

- Tray → **Move HUD...**: panel shows the dashed outline + footer hint; the log
  says `HUD move mode on - drag the panel with the left mouse button...`.
- Drag, release: log `HUD position saved: x=..., y=... (config.json).`; tray
  menu now shows **Lock HUD position** instead of **Move HUD...**.
- Right-click the panel (or tray → **Lock HUD position**): outline/hint gone,
  clicks pass through to the game again; dragging/clicking the panel in move
  mode never activates the tool or touches the game underneath.
- Tray → **Reset HUD position**: panel jumps back to `hud.anchor` + margins,
  config `hud.position` becomes `"anchor"` (`x`/`y` zeroed), log
  `HUD position reset to the configured corner (hud.anchor).`
- Hand-edit `"position": "free", "x": 15000, "y": -15000`: the panel starts
  clamped to the bottom-right corner of the virtual desktop rather than
  off-screen.

## 3. Speech tests (audio, no game)

```powershell
python ed_shield_callout.py --list-voices
python ed_shield_callout.py --test-tts
python ed_shield_callout.py --simulate "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2,25*2,100*2" --speak
python ed_shield_callout.py --simulate-hull "100,89*2,79*2,69*2,59*2,49*2,39*2,29*2,19*2,9*2" --speak
```

- `--list-voices` should show the Kokoro groups with `af_bella  <- current` in
  the American female row, the Piper voices below (`en_US-ljspeech-high`), and
  SAPI voices listed only as optional legacy.
- `--test-tts` prints `Testing speech (Kokoro (open source) voice 'af_bella',
  speed 1.0 (normal)): "Shields are at 90 percent. Shields are at 80 percent.
  Shields are at 70 percent."` then should audibly say that in the
  Bella voice (not Microsoft Zira/David) and print `Speech OK.`
- `--simulate ... --speak` and `--simulate-hull ... --speak` should speak every
  `>>> SPEAK:` line in order, including the special warning/recovery/hull
  phrases, with a short pause between them. The simulation disables drop-stale
  so no line is skipped; each new phrase takes ~1.5-2 s to synthesize (the
  first call also pays the model load), and repeated runs reuse `tts/cache/`
  and start immediately.

## 3b. Voice picker and no-console launcher (audio, no game)

Voice picker:

```powershell
choose_voice.bat
python ed_shield_callout.py --pick-voice --config "$env:TEMP\esc_test_config.json"
python ed_shield_callout.py --voice emma --test-tts --config "$env:TEMP\esc_test_config.json"
```

- `choose_voice.bat` opens a console showing `Current voice: af_bella (kokoro) -
  Bella (American English female)`, Kokoro language/gender groups (`American
  English female (8)  <- current`, ...), then `Piper voices (installed
  locally)` with `Piper (installed voices) (1)` and the `p` / `q` lines.
- Pick a group (e.g. `3` for British English female): the voices are listed
  numbered; pick one and it speaks the callout sample in that voice, then
  shows `[Enter] save ... [r] replay ... [n] next voice ... [b] back ... [q]
  cancel`. `n` auditions the next voice; `r` replays; `b` returns to the list;
  `q` exits without touching `config.json`.
- Pressing `Enter` prints `Saved: engine=kokoro, voice=<name> -> <config path>`
  and only `tts.voice` / `tts.engine` change in the config (other keys,
  formatting and comments-free layout survive; nothing else is rewritten).
- Type `bella` or `emma` at the main menu or inside a group to audition by
  nickname; ambiguous nicknames (e.g. `dora` exists as `ef_dora` and `pf_dora`)
  are reported as unknown there, so use the numbered list or the full name
  (`--voice dora` on the command line says `'dora' is ambiguous: ef_dora,
  pf_dora`).
- Non-English groups speak the same callout line in their language (e.g.
  Spanish female: `Escudos al 90 por ciento. Escudos al 80 por ciento. Escudos
  al 70 por ciento...`); all nine languages are
  bundled and synthesize without errors.
- A `picker_*` temp folder may appear under `tts/cache/` during the session and
  is removed when the picker exits. `--voice NAME` overrides the voice for one
  run only and leaves `config.json` byte-identical.
- Test the tray-driven picker last: right-click the tray icon, **Voice
  picker...**, pick a voice, press Enter, then Enter again to close the
  spawned console. The live log should show `Opening the voice picker...
  (live monitoring continues while it is open)`, then `Preparing voice: ...`,
  `Speech switched: ...` and `Voice updated: engine=..., voice=...` - then
  **Test voice** should speak in the new voice.
- While the picker console is open, live monitoring must keep running: HUD
  values/toasts and callouts (in the previous voice) keep updating, the tray
  status keeps changing, and choosing **Voice picker...** again logs `The voice
  picker is already open.` instead of opening a second one. Quitting from the
  tray while the picker is open must close the picker console too.
- If the new voice cannot start (e.g. temporarily rename the new engine's
  model file), the log says `The new voice could not start (...); keeping the
  previous speech engine.` and the old voice keeps speaking.

No-console launcher (with the release build, or run `launcher\build_launcher.bat`
first):

```powershell
.\ED-Shield-Callout.exe                      # live mode, no console window
.\ED-Shield-Callout.exe --simulate "100,74*2" --no-tts   # opens a console, exits 0
Start-Process .\ED-Shield-Callout.exe -ArgumentList --version -Wait -PassThru
```

- `.\ED-Shield-Callout.exe` with no arguments returns immediately, creates no
  window, and `ed_shield_callout.log` starts with `ED Shield Callout <version>
  ...`, `Speech ready ...`, `HUD overlay ready.`, `Tray icon ready ...`,
  `Waiting for EliteDangerous64.exe to start...`.
- The shield icon appears in the system tray; right-click shows the status
  line, **Test voice**, **Voice picker...**, **Move HUD...**, **Reset HUD
  position**, **Open log file**, **Quit ED Shield Callout**. Test voice speaks
  the 90/80/70 lines; Open log opens the log in Notepad; Quit stops the
  pythonw process and removes the icon.
- Launching a second `ED-Shield-Callout.exe` shows the "already running"
  message box instead of starting a second instance.
- `run_shield_callout.bat` with no arguments does the same (via `pythonw.exe`,
  with a brief console flash); `run_shield_callout.bat --list-voices` runs in
  console mode.
- `create_desktop_shortcut.ps1` should print `target: ...\ED-Shield-Callout.exe`
  (or `pythonw.exe` with arguments when the exe is absent).
- Rename `ed_shield_callout.py` temporarily or move the exe alone: the
  launcher shows a message box and writes `ed_shield_callout_launcher.log`.
- Wrong-download check (mirrors what a visitor gets from the repo's green
  `Code` → `Download ZIP` button): copy only the tracked source files
  (`ed_shield_callout.py`, `config.json` removed, no `tts/kokoro`, no
  `tts/pylibs`) into an empty folder, run the exe / bat with no arguments.
  The log should say `Kokoro speech did not start (Kokoro model not found:
  ...\tts\kokoro\kokoro-v1.0.onnx)` and mention
  `https://github.com/Porkenbeans/ed-shield-callout/releases/latest`, and a
  message box should appear starting `Speech could not start in ED Shield
  Callout.` with the Releases link while the tray icon still comes up.

## 4. In-game verification (Elite running, loaded in your ship)

Do this in Solo or a private group first. Keep the console window visible.

### 4a. Snapshot check: `--diagnose`

```powershell
python ed_shield_callout.py --diagnose
```

What a healthy run looks like:

- `Process: EliteDangerous64.exe pid=...`, `Module:` base/size, `SHA-256:
  b1e9c86ca6c3d7ea693cc86972562cedd6251702b19d1e1565b37108378ae8ae`,
  `Profile: Elite Dangerous 4.5.0.2`.
- `Status.json (...)`: file age small (a few seconds), Flags / ShieldsUp and
  Fuel matching what the game is doing.
- `--- Live StatusManager probe ---`: anchor -> slab plausible, `instance
  0x... (vtable OK)`, `fuel_main` / `fuel_reservoir` close to Status.json
  fuel, `ShieldsUp` matching.
- `--- FuelManager ---`: 7 candidates typically. Your ship is the one matching
  live StatusManager fuel, with a higher score (burn > 0 adds +4; matching
  main adds +4; matching reservoir adds +2).
- `--- DefenceSystem ---`: 7 candidates typically; your ship's shields % and
  hull % should move the right way when you take damage / regenerate, and
  shield charge (MJ) should be plausible for your shield generator.
- `--- Lock result ---`: `LOCKED: entity=0x... slot=0x...` and `Shields=...%`
  matching the `DefenceSystem` candidate for that entity. Exit code `0`.

If it prints `NOT LOCKED`, it also prints the reason (unreadable slab, N
candidates, no slot for entity, ...). Send that whole output.

### 4b. One-shot reading: `--once`

```powershell
python ed_shield_callout.py --once --wait 10
```

Expected: `Shields: 82.3%  Hull: 97.0%  Entity: 0x...  Slot: 0x...` and exit
code 0. Run it again after a few seconds of shield regen (or after taking a
hit) and confirm the percentage moved in the right direction.

### 4c. Live loop: controlled threshold tests

Start `python ed_shield_callout.py` (or `run_shield_callout.bat`) while in your
ship at full shields. Expected startup: `Speech ready (Kokoro ...)`,
`Attached: pid=...`, `Build: 4.5.0.2 ...`, then a status line every 5 s:

```
Shields 100.0% | Hull 99.6% | shield 7195 MJ | ShieldsUp=yes | fuel 32.0/0.86 | armed: 90, 80, 70, 60, 50, 40, 30, 20, 10 | hull armed: 90, 80, 70, 60, 50, 40, 30, 20, 10 | restore armed: (none)
```

Nothing is spoken yet. With `--verbose` you also see `Pre-rendering 22 callouts
in the background (cached in tts/cache)`; after roughly 40-58 s the first run
has all 22 phrases cached (9 shield warnings, 9 hull alerts, 4 recovery lines)
and `tts/cache/` holds those `.wav` files.

**Test "burst" + re-arm with Silent Running (no combat needed):**
A single confirmed 100% -> 0% drop is expected to speak only **"Shields are at
10 percent"** (the lowest decile crossed). Intermediate 80/70/60/50/40/30/20
warnings are only expected when shields actually persist at those levels long
enough to confirm (`confirm_samples` consecutive polls, 2 by default) - for
example slow damage from NPC fire. A one-step collapse like Silent Running
should never speak them.
1. Bind/toggle Silent Running while stationary in normal space. Shields
   collapse to 0 in one step, so the tool should speak only the lowest crossed
   threshold: **"Shields are at 10 percent"** (90 through 20 are consumed
   silently; 0% is silent by default unless you configured a 0% line).
2. Watch the status line while shields are down; `armed:` should be `(none)`
   and `restore armed:` should be `100, 75, 50, 25`.
3. Toggle Silent Running off and wait for shields to regenerate. No warning
   callouts happen on the way up. Expected recovery callouts as shields rise
   past each level (2 consecutive polls over it): **"Shields restored to 25
   percent."**, **"Shields restored to 50 percent."**, **"Shields restored to
   75 percent."**, **"Shields fully restored."**. `restore armed:` shrinks as
   each fires, and `armed:` returns to
   `90, 80, 70, 60, 50, 40, 30, 20, 10` once above 92%.

**Test each warning with real damage:** take shield hits from an NPC, a
wingmate, or by bumping a station/asteroid, walking shields down through each
decile:
- crossing 90% -> **"Shields are at 90 percent"**
- crossing 80% -> **"Shields are at 80 percent"**
- crossing 70% -> **"Shields are at 70 percent"**
- crossing 60% -> **"Shields are at 60 percent"**
- crossing 50% -> **"Shields are at 50 percent"**
- crossing 40% -> **"Shields are at 40 percent"**
- crossing 30% -> **"Shields are at 30 percent"**
- crossing 20% -> **"Shields are at 20 percent"**
- crossing 10% -> **"Shields are at 10 percent"**
- reaching 0% -> silent by default (HUD shows `SHIELDS OFFLINE`; add a `0`
  threshold+phrase or enable `announce_down` if you want a spoken line).
- hovering around 78-82% should NOT repeat 80% (hysteresis: only re-arms above
  82%); the 90% warning only re-arms above 92%, and the 70% warning only above
  72%. Hovering at 75% after the recovery callout should NOT repeat "restored to
  75%" (re-arms only below 73%).
- after regenerating above 82%, take another hit past 80% -> **"Shields are at
  80 percent"** again. After dipping below 73% and regenerating past 75% ->
  **"Shields restored to 75 percent."** again.
- note on bursts: if one hit jumps across several thresholds, only the lowest
  crossed one speaks (e.g. 100% -> 80% says "Shields are at 80 percent" and
  consumes 90 silently; 95% -> 40% says "Shields are at 40 percent"; 100% -> 0%
  says "Shields are at 10 percent"). The console still logs the intermediate
  `armed:` state.

**Test hull alerts with real hull damage:** use a ship with weak shields (or
let a wanted NPC / wingmate / station shoot past your shields; ramming
asteroids/station works too, and Silent Running + collision damages hull
without shields). With hull at 100% and
`hull armed: 90, 80, 70, 60, 50, 40, 30, 20, 10`:
- crossing 90% hull -> **"Hull is at 90 percent"**; HUD shows a red
  `HULL WARNING` toast and the 90 tick on the hull bar lights red with the hull
  bar/percentage red. `hull armed:` loses 90.
- crossing 80% hull -> **"Hull is at 80 percent"**; the 80 hull tick lights red
  (not a shield tick).
- crossing 70% -> **"Hull is at 70 percent"**, 60% -> **"Hull is at 60
  percent"**, 50% -> **"Hull is at 50 percent"**, 40% -> **"Hull is at 40
  percent"**, 30% -> **"Hull is at 30 percent"**, 20% -> **"Hull is at 20
  percent"**, 10% -> **"Hull is at 10 percent"**. Hull alerts at or below 50%
  are treated as critical hull alerts.
- hovering around 78-82% hull does not repeat 80%; a single poll blip below a
  hull threshold does not speak (2-poll confirmation).
- one big hit from 90% straight to 40% announces only **"Hull is at 40
  percent"** (lowest crossed; 80/70/60/50 are consumed silently).
- **Repair to re-arm:** at 50% hull, repair past 52% (station repair, AFMU, or
  respawn) - the red hull highlight clears and 50 re-arms after 2 consecutive
  polls above 52%. Take another hit below 50% -> "Hull is at 50 percent"
  speaks again. A single 53% spike does not re-arm it. There are no "hull
  restored" callouts on the way up.
- **Silent hull baseline:** start the tool with hull already at ~75%. Status
  line shows `hull armed: 70, 60, 50, 40, 30, 20, 10` and nothing is spoken
  for the 90/80 levels you are already below. Later hull damage past 70%
  speaks normally, and repairing above 92% re-arms 90 (above 82% re-arms 80,
  and so on).
- **Shield/hull independence:** a shield hit crossing 50% must not consume the
  hull 50% alert, and a hull hit must not consume a shield threshold. If shields
  go offline while hull crosses 50%, the critical hull toast
  (`Hull is at 50 percent`) outranks the low-shields warning, while the
  50 hull tick and red hull bar still light up (highlights are independent of
  which toast wins). A configured 0% offline toast outranks everything.

**Test fast-burst pacing:** during the damage run, if shields fall several
levels per second, you may hear only the latest crossed level (for example
"Shields are at 30 percent" after a rapid collapse through 90..40, or with
custom sub-10% thresholds the lowest configured level). That is `tts.drop_stale`
working: queued-but-unspoken warnings are skipped so the voice stays current,
while critical shields-offline (a configured 0%/`announce_down` line) and
critical hull alerts are never discarded by routine speech; the console log
shows every line that was triggered. Set `"drop_stale": false` to hear every
single line in order instead.

**Test single-sample noise does not re-arm (v1.5.5):**
- `--simulate "100,70,100*2" --no-tts` should NOT say "Shields fully restored."
  (the single 70% sample never confirmed the drop, so the 100% recovery is
  not armed by it).
- `--simulate "100,74*2,84,74*2" --no-tts` should say "Shields are at 80
  percent" once (the single 84% spike does not re-arm 80%).
- `--simulate "100,74*2,84*2,74*2" --no-tts` should say it twice (two 84%
  samples re-arm it).
- `--simulate "100,49*2,24*2,9*2,0*2" --no-tts` should speak "Shields are at 50
  percent", "Shields are at 30 percent", "Shields are at 10 percent" only
  (bursts announce the lowest crossed level; 0% is silent by default).
- `--simulate "100,89*2,79*2,69*2" --no-tts` should speak "Shields are at 90
  percent", "Shields are at 80 percent", "Shields are at 70 percent" in order;
  `100,79*2,69*2` should speak only "Shields are at 80 percent" then "Shields
  are at 70 percent" (the 90% warning is consumed silently in the burst to
  79%, the 70% warning stays armed).
- `--simulate "100,89*2,86*2,89*2" --no-tts` should speak "Shields are at 90
  percent" once only (hysteresis: 86% is not above 90 + 2).
- `--simulate "100,0*2,25*2,50*2,75*2,100*2" --no-tts` should speak "Shields
  are at 10 percent", then restored 25 / 50 / 75 / fully restored.
- Same checks with `--simulate-hull` (`100,74*2,84,74*2` etc.) and the SAPI
  engine if configured (`"engine": "sapi"`).

**Test stale-telemetry handling (v1.5.5):** while locked onto your ship, cause
a real telemetry stall (a load screen / main-menu transition or another real
pause in memory reads). Focus changes alone (alt-tab) may not interrupt memory
reads and are not a reliable way to simulate missing telemetry; the
deterministic offline suite covers the timer paths. Watch:
- 1-2 missed polls: no HUD flicker, no false warnings, tray still shows the
  live shield value. A missing sample breaks a pending confirmation immediately.
  If only hull is missing, shield confirmations continue normally.
- Missing for about a second (`max(1 s, 3 / poll_hz)`): HUD switches to
  `SEARCHING FOR SHIP`, tray status becomes `Waiting for fresh ship telemetry`,
  and the log prints `Telemetry stale for ... (no valid readings); HUD and tray
  switched to searching until data returns.` Old values are not shown as live
  and never read as 0%.
- When valid readings return: log prints `Telemetry recovered after ...;
  live updates resumed.`, HUD/tray resume live values, and partial
  confirmations from before the gap do not combine with samples after it.
- If the loop itself stalls long enough between two valid readings (so no poll
  returns missing), the log prints `Telemetry gap ... between readings; pending
  confirmations cleared.`; confirmed armed thresholds for the same ship stay,
  a pre-stall partial confirmation cannot pair with the post-stall sample, and
  there is no false stale/HUD flicker.
- With `"display.status_line": false`, the console status line is off but the
  tray status still updates on `status_interval_s` (default 5 s) with the live
  shield value.
- If the HUD is visible, its top-right label mirrors `poll_hz` (e.g. set
  `"poll_hz": 10` -> `LIVE · 10 Hz`).

**Test live voice switching + ship change (v1.5.5):** trigger an alert (e.g.
Silent Running shield collapse to the 10% callout or a hull warning), then
immediately use tray ->
**Voice picker...** and save a different voice. The old voice should finish its
current line and any already-queued line before the new voice takes over; the
confirmed alert must not be cut off and you should never hear two voices at
once. A failed/unsupported voice switch should keep the previous voice
working. If you swap ships / die and redeploy / exit the game while an
old-ship alert is still queued or being synthesized, it must not start playing
over the new session. The old toast and threshold highlights should clear before
the fresh baseline (a manual **Test voice** line may still finish).
Quitting while a new voice is still loading or a synthesis request is stalled
should return promptly and leave no
temporary WAV/`.part` files behind in `%TEMP%\ed_shield_callout_tts` or
`tts/cache/`.

**Test journal rotation / archived journal:** during a live session
watch the log across an Elite journal rotation (new session / ship change).
Unread complete lines from the end of the old journal should be processed once,
before the new journal's first lines; after the switch the old archived
journal's historical events must not replay. If the current journal file
disappears while older archives remain, the tool should stay quiet instead of
replaying an archive, and then pick up a genuinely new journal from its start
as soon as it appears, even if an archived journal's timestamp was touched
newer in the meantime. The new journal's events should be announced once, in
order, without requiring another write to it.

**Test silent baseline:** get your shields below 90% (e.g. ~75%) before
starting the tool, then launch it. The status line should show
`armed: 70, 60, 50, 40, 30, 20, 10` and `restore armed: 100, 75`; nothing is
spoken for the 90/80 levels you were already below. Crossing 70% later speaks
normally, and regenerating past 75% and 100% plays their recovery callouts.

**Test ship-change relock:** dock, swap to another ship in the shipyard (or
use the journal `Resurrect`/`Died` path by dying/redeploying). Expected log:
`Journal: ShipyardSwap (...) -> relocking, re-baselining`, then a fresh
baseline with no spurious announcements.

**Test game exit handling:** close Elite while live mode is running. Expected:
`EliteDangerous64.exe exited (pid ...).` and it goes back to `Waiting for
EliteDangerous64.exe to start...`.

`--verbose` adds per-poll debug lines (shield/hull %, entity, slot) and
journal `ShieldState`/`HullDamage` notes while you test. If `announce_down:
true` is set in `config.json`, also verify **"Shields down"** at 0% in addition
to any configured 0% phrase, and that it does not repeat until shields recover
above `down_epsilon + 2.0`.

### What to report back if something fails

Run `--diagnose` while loaded in your ship and share the whole output; if it
locks but callouts misbehave, run live mode with `--verbose --log-file
shield_test.log`, reproduce, and share `shield_test.log`.
