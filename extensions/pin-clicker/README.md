# AE2Claude PinClicker

Current extension version: PinClicker 0.6.1. The AE2Claude v4.5.0 historical
acceptance covers AE 2025 25.6.4x3 and Beta 27.0x58 on Windows x64.

## Endpoints (listen on `127.0.0.1:8891`)

| Method | Path | Purpose |
|---|---|---|
| GET  | `/health` | Liveness, AE version, mouse subsystem status |
| POST | `/eval` | Run arbitrary ExtendScript, JSON-decoded result |
| GET  | `/viewer-state` | Active composition, viewer zoom, view options |
| POST | `/click-screen` | Synthesize a left click at absolute screen coords (uses `SendInput` via koffi) |
| POST | `/begin-session` | Snapshot active item / selection / solo / enabled / time / tool |
| POST | `/end-session` | Restore snapshot |

`/place-pin`, viewer↔screen mapping, session restore, and version-independent
`AE_CApplication*` window discovery are available in v0.6.

## Why this exists

HANDOFF for `F:/claude/projects/原画skill制作` established that JSX / SDK alone cannot
create *real* Puppet pins — only a real viewer click initializes the mesh binding.
We need a reliable in-process click endpoint that does not depend on third-party panels.

## Install / update

The extension is maintained in `AE2Claude/extensions/pin-clicker`, inside the
main repository rather than a separate project.

From the extracted AE2Claude package, run
`npm ci --omit=dev --no-audit --no-fund --prefix extensions/pin-clicker`.
Copy the complete `extensions/pin-clicker` directory, including its local
`node_modules`, to `%APPDATA%\Adobe\CEP\extensions\AE2ClaudePinClicker`.
Alternatively, link that destination to the extracted directory. The core AEX
deployer does not install this optional CEP panel.

For this unsigned development panel, enable `PlayerDebugMode` as the string `1`
under the `HKCU\Software\Adobe\CSXS.<version>` key used by your AE CEP runtime.
Restart AE and open AE2Claude PinClicker from Window > Extensions.
Its CEP endpoint uses 8891; the Python helper's AE bridge endpoint uses 18889.

### Older CEP Node runtimes (AE 2024)

Koffi requires N-API 8. AE 24.5 ships CEP Node 15.9 with an older N-API,
so its input/window module cannot load in-process. Install Node 18+ separately
and create `input-runtime.json` in the installed extension directory:

```json
{
  "nodeExecutable": "C:/absolute/path/to/node.exe"
}
```

This explicit configuration enables a hidden, one-shot Node worker over stdin/stdout;
it opens no additional network listener and uses the same native input implementation.
The CEP call has a 30-second deadline. Clicks, drags and key sequences with more
than 25 seconds of scheduled delays are rejected before sending input. A separate
supervisor starts the input worker, records down/up transitions in a temporary
journal and releases outstanding controls if the worker exits or times out. Each call starts a process, so input
operations have additional latency. Current runtimes with N-API 8+ stay in-process.
No executable is downloaded or discovered automatically. Missing/invalid configuration
keeps input unavailable with a diagnostic in `/health`; `input_backend` reports
`external-node` or `in-process` after successful initialization.

For installations running multiple AE releases, an optional `hostPorts` map in
the same file selects a loopback port by host major.minor (for example,
`"hostPorts": {"25.6": 8925}`). The default port is 8891.

Restart AE after deploying the changed extension files. Verify `/health` and a real
operation: readiness alone does not prove that Windows accepted input into the target.

After editing `client/main.js` or `CSXS/manifest.xml`, fully restart AE for the
panel to reload (panel JS is not hot-reloaded).

## koffi SendInput

`client/main.js` loads `koffi` from local `node_modules` and defines an `INPUT`
struct that matches Windows x64 layout. Mouse clicks use `MOUSEEVENTF_ABSOLUTE`
over the virtual desktop — caller must pass physical screen pixels.

## Pin calibration diagnostics

Layer calibration compares the visible and hidden frames in memory. To keep both desktop screenshots for local troubleshooting, set `AE2CLAUDE_PIN_DIAGNOSTICS_DIR` to your chosen directory for that run.
