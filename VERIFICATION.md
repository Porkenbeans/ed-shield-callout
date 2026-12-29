# 2.0.0 release verification — 2026-12-29

## Automated results

| Check | Result |
|---|---|
| Python regression suite | 100 passed |
| JavaScript model/control/travel suite | 70 passed |
| Native Windows pin/control smoke | Passed; actual topmost flag and responsiveness |
| No-console EXE/base-Python launcher smoke | Passed |
| Six-ship browser/lifecycle/fallback smoke | Passed; no external UI requests |
| Official-status persistence and invalid-data recovery | Passed |
| Travel modes, toggle and reduced motion | Passed |
| Editable Blender-source audit | Passed; no packed/linked reference images |
| Public-source privacy/path/size audit | Passed |
| Legacy source preservation | All 18 relocated files preserved |
| Vendored reader and speech worker | Unmodified v1.5.7 snapshots |

The **actual portable bundle**, not just the development environment, passed:

- **2,844 manifested files**, all verified before and after testing.
- Native EXE opens a responsive 2.0.0 WebView2 demo using base Python.
- All six packaged Blender base hulls render without JavaScript errors or
  external UI requests.
- Packaged Bella worker/libraries/models generate a valid **24 kHz mono WAV**;
  the sample was **not played**.
- No old installation, development venv, game access or automatic demo speech
  was needed for this gate.

The packaging tests specifically retain Python.NET's `runtime/` libraries and
Kokoro's versioned internal `config.json`, while still excluding user config,
settings, sessions, caches, logs and environment files. These regressions were
found and corrected before publication.

## Download identity

- File: `ED-Shield-Callout-2.0.0.zip`
- Size: **413,133,734 bytes**
SHA-256:

```text
3184b3c5be298b03808f08764afb98b46b2a35cb6c005b6372ceff937a5c29d3
```

## Scope and remaining checks

These are offline/fixture-based results, not certification of live gameplay,
long-session stability, game-exact mesh fidelity or approval by Frontier.
Check real shield/hull callouts, ship swaps and travel transitions in-game when
convenient, keeping the v1 rollback available. Native/windowed tests deliberately
open windows; run them only with permission and when they will not interrupt
foreground or full-screen use. File hashes/source checks do not open the app.
