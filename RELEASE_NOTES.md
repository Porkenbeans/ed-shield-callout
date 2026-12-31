**[Download ED-Shield-Callout-2.1.0.zip](https://github.com/Porkenbeans/ed-shield-callout/releases/download/v2.1.0/ED-Shield-Callout-2.1.0.zip)** · [SHA-256 checksum](https://github.com/Porkenbeans/ed-shield-callout/releases/download/v2.1.0/SHA256SUMS.txt)

## What's new in 2.1.0

- **Shield recharge ETA:** Shield Integrity now estimates the time to 100% at your recent recharge rate. The countdown appears after at least two seconds of sustained gains. Damage, a pause or lost telemetry clears it. Rebuilding an offline shield is tracked separately from charging an active one.
- **Shield collapse and restoration:** The shield breaks into red panels as it drops. A blue wave rebuilds the envelope when protection returns.
- **Damage ripples:** Waves spread across the shield when its strength falls. Larger losses produce stronger waves. The effect represents total shield loss, not a hit direction.
- **Combat dashboard:** Compare the last 60 seconds of shields and hull integrity on one chart. Gaps indicate missing readings. Overheating and danger warnings appear independently, and event times now include seconds.

**Shield damage ripples** and **Shield transitions** have separate switches in Settings. Both default to on and respect Windows reduced motion.

### Try it in Demo flight

Watch the shield collapse at **0:31** and reform just after **0:37**. The recharge estimate appears around **0:40** and reaches full charge at **1:00**. Demo flight uses simulated readings and mutes automatic callouts.

### Install or upgrade

Requires **Windows 10/11 x64, Python 3.12 x64 and Microsoft Edge WebView2 Runtime**. The release ZIP includes the UI libraries, six detailed ship prototypes and offline Kokoro/Bella voice assets. GitHub's automatic source archives omit the bundled dependencies.

1. Close the previous app to avoid duplicate voice callouts.
2. Extract the **entire release ZIP** into a new folder. Keep your old folder for rollback.
3. Run `ED-Shield-Callout.exe`. Existing v2 preferences carry over. Optionally run `create_shortcut.ps1` to update the desktop shortcut.

[Upgrade guide for v1 and Ship Monitor](https://github.com/Porkenbeans/ed-shield-callout/blob/v2.1.0/README.md#upgrading) · [Verification](https://github.com/Porkenbeans/ed-shield-callout/blob/v2.1.0/VERIFICATION.md) · [Full changelog](https://github.com/Porkenbeans/ed-shield-callout/compare/v2.0.0...v2.1.0)

The existing read-only reader is unchanged. Unknown game builds fail closed. This fan project is not affiliated with or endorsed by Frontier Developments.
