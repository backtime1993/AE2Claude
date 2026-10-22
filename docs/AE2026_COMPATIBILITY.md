# AE 2026 compatibility — 2026-10-22

## Changes

- Installer accepts `Adobe After Effects 2026` explicitly and through `-AllSupported`.
- Without a running target, default deployment prefers installed Beta, then the
  newest supported release. `-AdobeRoot` supports custom Adobe parent directories.
- Modal diagnostics recognize standard 2023–2026 and Beta executable paths.
  The exact `AE2CLAUDE_UI_EXE` override remains available; multiple main windows
  are rejected rather than silently selecting a different AE instance.
- Native `refresh_ui` discovers `AE_CApplication_*` only in its own process.
  Missing windows and failed message posting return errors rather than false success.
- Windows CI runs the new native window regression.

## Verified locally

- Python suite: 334 tests, 270 passed, 64 skipped, 0 failures.
- New compatibility suite: 5 tests passed; installation verification used temporary
  fixture files, not an actual 2026 installation.
- Release x64 AEX built successfully with MSVC v143; existing compiler warnings remain.
- Native window tests passed for 26.0, 26.1, 26.6 and 27.0 classes using test windows.
- Native queue tests passed, including 500 cancellation races. Both standalone
  native tests compiled with `/W4 /WX`.
- AEX SHA-256: `08284a28e915d3c8f959ca7aa4cef534681fb5eb5151e145b0cf477bf625fa93`.

Local logs, result JSON and previous AEX backup:
`artifacts/ae2026-20261022-190245/` (not tracked).

## Remaining host acceptance

No AE 2026 release installation was found in the default Adobe directory or Windows
uninstall registry. Existing AE installations were not modified. AEX loading in
26.x, bridge readiness, real project access and native operations are therefore
not yet verified. Remote CI has not run for this local commit.

After locating/installing AE 2026, deploy to that exact target, verify file hashes,
start that host, confirm `app.version` is 26.x and run the live checks described
in [BUILDING.md](BUILDING.md#ae-202626x). Retain the previous AEX for rollback.
