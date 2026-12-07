"""Bounded, project-safe AE2Claude pressure test.

The write phase only runs when After Effects has an empty, unsaved project.
All generated comps and layers are removed before the phase returns.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import random
import threading
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ae_bridge import AEBridge, configured_bridge_port, pin_port_for_bridge  # noqa: E402
from ae2claude_mcp.server import ae_ping  # noqa: E402


_BUSY_COUNT_LOCK = threading.Lock()
_BUSY_COUNTS = {"rejections": 0}


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
    return ordered[index]


def summarize(name: str, timings: list[float], errors: list[str]) -> dict[str, Any]:
    return {
        "name": name,
        "requests": len(timings) + len(errors),
        "passed": len(timings),
        "failed": len(errors),
        "latencyMs": {
            "mean": round(statistics.fmean(timings), 3) if timings else None,
            "p50": round(percentile(timings, 0.50), 3) if timings else None,
            "p95": round(percentile(timings, 0.95), 3) if timings else None,
            "max": round(max(timings), 3) if timings else None,
        },
        "errors": errors[:20],
    }


def run_parallel(
    name: str,
    count: int,
    workers: int,
    operation: Callable[[], None],
) -> dict[str, Any]:
    timings: list[float] = []
    errors: list[str] = []

    def measured() -> float:
        started = time.perf_counter()
        operation()
        return (time.perf_counter() - started) * 1000

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(measured) for _ in range(count)]
        for future in as_completed(futures):
            try:
                timings.append(future.result())
            except Exception as exc:  # pressure-test aggregation boundary
                errors.append(f"{type(exc).__name__}: {exc}")
    return summarize(name, timings, errors)


def get_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.loads(response.read())


def post_jsx(source: str, *, retry_busy: bool = False, retry_seconds: float = 5.0) -> dict[str, Any]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{configured_bridge_port()}/jsx",
        data=source.encode("utf-8"),
        headers={"Content-Type": "text/plain; charset=utf-8"},
    )
    deadline = time.monotonic() + retry_seconds
    attempts = 0
    while True:
        if attempts and time.monotonic() >= deadline:
            return payload
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read())
        if not (retry_busy and payload.get("ok") is False
                and payload.get("kind") == "busy"
                and payload.get("outcome") == "not_started"
                and payload.get("retrySafe") is True):
            return payload
        with _BUSY_COUNT_LOCK:
            _BUSY_COUNTS["rejections"] += 1
        attempts += 1
        remaining = deadline - time.monotonic()
        if remaining <= 0 or attempts >= 100:
            return payload
        time.sleep(min(remaining, 0.005 * 2 ** min(attempts, 4) + random.uniform(0, 0.005)))


def process_snapshot() -> list[dict[str, Any]]:
    script = (
        "Get-Process -Name 'AfterFX*' -ErrorAction SilentlyContinue | "
        "Select-Object Id,ProcessName,WorkingSet64,PrivateMemorySize64,Handles,StartTime | "
        "ConvertTo-Json -Compress"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    value = json.loads(completed.stdout)
    return value if isinstance(value, list) else [value]


def run_write_cycles(cycles: int, layers_per_cycle: int) -> dict[str, Any]:
    probe = """
(function () {
    return JSON.stringify({
        file: app.project.file ? app.project.file.fsName : null,
        items: app.project.numItems
    });
}())
"""
    with AEBridge(timeout=30) as ae:
        project_state = json.loads(ae.run_jsx(probe))
        if project_state["file"] is not None or int(project_state["items"]) != 0:
            return {
                "ok": False,
                "skipped": True,
                "reason": "write pressure requires an empty, unsaved AE project",
                "projectState": project_state,
            }

        jsx = f"""
(function () {{
    var cycles = {cycles};
    var layersPerCycle = {layers_per_cycle};
    var createdLayers = 0;
    var checksum = 0;
    app.beginUndoGroup("AE2Claude bounded pressure test");
    try {{
        for (var cycle = 0; cycle < cycles; cycle++) {{
            var comp = null;
            try {{
                comp = app.project.items.addComp(
                    "__AE2CLAUDE_STRESS_" + cycle,
                    640,
                    360,
                    1,
                    3,
                    30
                );
                for (var index = 0; index < layersPerCycle; index++) {{
                    var layer = comp.layers.addText("stress_" + cycle + "_" + index);
                    layer.property("ADBE Transform Group").property("ADBE Position")
                        .setValue([32 + (index % 10) * 60, 32 + (index % 5) * 60]);
                    var opacity = layer.property("ADBE Transform Group").property("ADBE Opacity");
                    opacity.setValueAtTime(0, 0);
                    opacity.setValueAtTime(1, 100);
                    opacity.setValueAtTime(2, 50);
                    checksum += opacity.numKeys + layer.index;
                    createdLayers++;
                }}
                if (comp.numLayers !== layersPerCycle) {{
                    throw new Error("layer count mismatch");
                }}
            }} finally {{
                if (comp !== null) {{
                    comp.remove();
                }}
            }}
        }}
    }} finally {{
        app.endUndoGroup();
    }}
    return JSON.stringify({{
        ok: app.project.numItems === 0,
        cycles: cycles,
        layersPerCycle: layersPerCycle,
        createdLayers: createdLayers,
        checksum: checksum,
        remainingItems: app.project.numItems
    }});
}}())
"""
        started = time.perf_counter()
        result = json.loads(ae.run_jsx(jsx, timeout=max(60_000, cycles * layers_per_cycle * 250)))
        result["durationMs"] = round((time.perf_counter() - started) * 1000, 3)
        result["skipped"] = False
        return result


def run_agent_property_pressure(operation_count: int) -> dict[str, Any]:
    """Compare repeated bridge calls with one bounded native property batch."""
    operation_count = max(1, min(int(operation_count), 256))
    with AEBridge(timeout=120) as ae:
        project_state = json.loads(
            ae.run_jsx(
                "JSON.stringify({file:app.project.file?app.project.file.fsName:null,"
                "items:app.project.numItems})"
            )
        )
        if project_state["file"] is not None or int(project_state["items"]) != 0:
            return {
                "ok": False,
                "skipped": True,
                "reason": "agent property pressure requires an empty, unsaved AE project",
                "projectState": project_state,
            }

        setup = json.loads(
            ae.run_jsx(
                "(function(){var c=app.project.items.addComp('__AE2CLAUDE_AGENT_STRESS__',"
                "640,360,1,3,30);var l=c.layers.addSolid([0.1,0.2,0.3],'agent_probe',"
                "100,100,1,3);c.openInViewer();return JSON.stringify({compId:c.id,"
                "layerId:l.id,sourceId:l.source.id,folderId:l.source.parentFolder.id});})()"
            )
        )
        layer = {"id": int(setup["layerId"])}
        position = ["ADBE Transform Group", "ADBE Position"]
        opacity = ["ADBE Transform Group", "ADBE Opacity"]
        result: dict[str, Any] | None = None
        try:
            inspection = ae.inspect_properties(
                layer, ["ADBE Transform Group"], max_depth=2, max_nodes=64,
                backend="native",
            )
            if not inspection.get("ok") or not inspection.get("streams"):
                raise RuntimeError(f"property inspection failed: {inspection}")

            started = time.perf_counter()
            individual_values = [
                ae.get_property(layer, position, backend="native")
                for _ in range(operation_count)
            ]
            individual_ms = (time.perf_counter() - started) * 1000

            operations = [{"action": "get", "path": position}] * operation_count
            dry_run = ae.property_batch(
                layer, operations, dry_run=True, backend="native"
            )
            started = time.perf_counter()
            batched = ae.property_batch(layer, operations, backend="native")
            batch_ms = (time.perf_counter() - started) * 1000

            write_ops = [
                {"action": "set", "path": opacity, "value": 10 + (index % 81)}
                for index in range(operation_count)
            ]
            write_result = ae.property_batch(
                layer,
                write_ops,
                undo_name="AE2Claude agent property pressure",
                backend="native",
            )
            final_opacity = ae.get_property(layer, opacity, backend="native")
            expected_opacity = 10 + ((operation_count - 1) % 81)
            ok = (
                bool(dry_run.get("ok"))
                and bool(batched.get("ok"))
                and bool(write_result.get("ok"))
                and len(individual_values) == operation_count
                and len(batched.get("results", [])) == operation_count
                and abs(float(final_opacity) - expected_opacity) < 0.001
            )
            result = {
                "ok": ok,
                "skipped": False,
                "operations": operation_count,
                "backend": batched.get("backend"),
                "inspectionNodes": inspection.get("count"),
                "dryRun": dry_run.get("ok"),
                "individualMs": round(individual_ms, 3),
                "batchMs": round(batch_ms, 3),
                "speedup": round(individual_ms / batch_ms, 2) if batch_ms else None,
                "finalOpacity": final_opacity,
                "expectedOpacity": expected_opacity,
            }
            return result
        finally:
            cleanup_remaining = int(
                ae.run_jsx(
                    "(function(){var ids=[" + str(int(setup["compId"])) + ","
                    + str(int(setup["sourceId"])) + "," + str(int(setup["folderId"]))
                    + "];for(var i=0;i<ids.length;i++){try{var x=app.project.itemByID(ids[i]);"
                    "if(x)x.remove();}catch(e){}}return app.project.numItems;})()"
                )
            )
            if result is not None:
                result["remainingItems"] = cleanup_remaining
                result["cleanupOk"] = cleanup_remaining == 0
                result["ok"] = bool(result["ok"]) and cleanup_remaining == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ae-major", type=int, default=27, help="Expected host major version; prevents testing the wrong running AE")
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--write-cycles", type=int, default=12)
    parser.add_argument("--layers-per-cycle", type=int, default=30)
    parser.add_argument("--agent-operations", type=int, default=200)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.environ.setdefault("AE2CLAUDE_PORT", "18925" if args.ae_major == 25 else "18889")

    if args.ae_major < 1:
        parser.error("ae-major must be positive")
    if args.requests < 1 or args.workers < 1:
        parser.error("requests and workers must be positive")
    if args.write_cycles < 0 or args.layers_per_cycle < 1:
        parser.error("invalid write pressure bounds")
    if not 1 <= args.agent_operations <= 256:
        parser.error("agent-operations must be between 1 and 256")

    output = args.output or (
        ROOT / "artifacts" / "stress" / f"stress-{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)

    before = process_snapshot()

    def bridge_health() -> None:
        payload = get_json(f"http://127.0.0.1:{configured_bridge_port()}/health")
        if payload.get("status") != "ok" or not payload.get("module_available"):
            raise RuntimeError(f"bad bridge health: {payload}")

    def pin_health() -> None:
        payload = get_json(f"http://127.0.0.1:{pin_port_for_bridge(configured_bridge_port())}/health")
        if not str(payload.get("ae", {}).get("version", "")).startswith(str(args.ae_major) + "."):
            raise RuntimeError("PinClicker is connected to a different AE version")
        if not payload.get("ok") or payload.get("extension_version") != json.loads((ROOT / "extensions/pin-clicker/package.json").read_text(encoding="utf-8"))["version"]:
            raise RuntimeError(f"bad PinClicker health: {payload}")

    def jsx_read() -> None:
        payload = post_jsx("app.version", retry_busy=True)
        if not payload.get("ok") or not str(payload.get("result", "")).startswith(str(args.ae_major) + "."):
            raise RuntimeError(f"bad JSX response: {payload}")

    # Fail before fixture writes if either endpoint belongs to another host.
    bridge_health()
    pin_health()
    jsx_read()

    suites = [
        run_parallel("bridge-health", args.requests, args.workers, bridge_health),
        run_parallel("pinclicker-health", args.requests, args.workers, pin_health),
        run_parallel("jsx-read", args.requests, args.workers, jsx_read),
    ]

    mcp_timings: list[float] = []
    mcp_errors: list[str] = []
    for _ in range(max(20, args.requests // 4)):
        started = time.perf_counter()
        try:
            payload = ae_ping()
            if not payload.get("ok") or not payload.get("bridge", {}).get("connected"):
                raise RuntimeError(f"bad MCP facade response: {payload}")
            mcp_timings.append((time.perf_counter() - started) * 1000)
        except Exception as exc:
            mcp_errors.append(f"{type(exc).__name__}: {exc}")
    suites.append(summarize("mcp-ae-ping", mcp_timings, mcp_errors))

    # The selected application may have changed during the read pressure.
    pin_health()
    jsx_read()
    write_result = run_write_cycles(args.write_cycles, args.layers_per_cycle)
    agent_result = run_agent_property_pressure(args.agent_operations)
    after = process_snapshot()
    failures = sum(int(suite["failed"]) for suite in suites)
    write_failed = not write_result.get("ok", False)
    agent_failed = not agent_result.get("ok", False)
    report = {
        "ok": failures == 0 and not write_failed and not agent_failed,
        "timestamp": datetime.now().astimezone().isoformat(),
        "bounds": {
            "aeMajor": args.ae_major,
            "requestsPerReadSuite": args.requests,
            "workers": args.workers,
            "writeCycles": args.write_cycles,
            "layersPerCycle": args.layers_per_cycle,
            "agentOperations": args.agent_operations,
        },
        "processBefore": before,
        "processAfter": after,
        "suites": suites,
        "backpressure": {"busyRejections": _BUSY_COUNTS["rejections"], "retryDeadlineSeconds": 5, "maxAttempts": 100, "policy": "retry only busy + not_started + retrySafe=true"},
        "writePressure": write_result,
        "agentPropertyPressure": agent_result,
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": report["ok"],
        "report": str(output),
        "suites": suites,
        "backpressure": {"busyRejections": _BUSY_COUNTS["rejections"], "retryDeadlineSeconds": 5, "maxAttempts": 100, "policy": "retry only busy + not_started + retrySafe=true"},
        "writePressure": write_result,
        "agentPropertyPressure": agent_result,
    }, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
