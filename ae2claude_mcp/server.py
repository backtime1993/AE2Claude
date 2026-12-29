"""Official MCP server facade for the native AE2Claude bridge."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from ae_bridge import AEBridge

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent

from . import __version__
from .inspection import api as inspection
from .catalog import prepare_script, resolve_script, search_scripts
from .agent_runtime import EVENTS, JOBS, execute_batch, instance_ports
from .capabilities import capabilities
from .checkpoints import create_checkpoint, list_checkpoints, protected_checkpoint, revert_checkpoint
from .previews import render_preview
from . import script_library, mobar
from .mobar_surface import make_tool
from .skills import discover_skills, prepare_skill, execute_skill, run_skill
from .production import READ_ACTIONS, normalize as normalize_production, invoke as invoke_production
from .runtime import (
    approval_mode,
    authorize,
    bridge,
    bridge_result_error,
    call_bridge_method,
    classify_bridge_method,
    is_enabled,
    kill_switch_path,
    public_bridge_methods,
    require_enabled,
    set_enabled,
)

import os

class BridgeMCP(FastMCP):
    async def call_tool(self, name: str, arguments: dict[str, Any]):
        # FastMCP pre-parses string arguments and normally drops unknown fields.
        # Preserve the same strict input contract as the CLI before any host work.
        if name.startswith("ae_") and name[3:] in inspection.ACTIONS:
            model = inspection.ACTIONS[name[3:]][0]
            model.model_validate(arguments)
        return await super().call_tool(name, arguments)

    async def list_tools(self):
        all_tools = await super().list_tools()
        if os.environ.get("AE2CLAUDE_TOOL_PROFILE","compact") == "full":
            return all_tools
        names = {"ae_tools","ae_invoke","ae_overview","ae_native_status","ae_batch","ae_snapshot_diff",
                 "ae_preview_frames","ae_compare_frames","ae_production","ae_prepare_image","ae_capabilities",
                 "ae_events","ae_apply_plan","ae_edit_shot","ae_skill_run","ae_checkpoint","ae_task","ae_trace_pixel"}
        return [t for t in all_tools if t.name in names]

mcp = BridgeMCP(
    "AE2Claude",
    instructions="Inspect the AE project first. Search MoBar Panel 2 by Chinese name or command ID with ae_tools or ae_mobar_help. Discover named actions and schemas with ae_tools, then use ae_invoke. Choose a unique request_id before writing when supported. On disconnect query ae_receipt via ae_invoke. Never replay ambiguous writes. Use ae_apply_plan with snapshot.expected and one undo group. Inspect frames after edits. Use ae_instances to target a specific editor, ae_rehearse_edit for a copy, and ae_watch_impact to check shared comps.",
    json_response=True,
)


# Leave headroom below the broker's 180-second default tool deadline.
# Longer scripts must use ae_submit, which returns a task ID immediately.
MAX_SYNC_SCRIPT_TIMEOUT_MS = 120_000


@mcp.tool()
def ae_production(action: str, options: dict[str, Any] | None = None,
                  dry_run: bool = True, confirm: bool = False) -> dict[str, Any]:
    """Structured authoring: essential_graphics/properties, shape_contents, expose_control, rename_control,
    template_settings, essential_property, export_mogrt, shape_operator, stroke_dashes, text_range,
    keyframe_interpolation, create_folder, project_items, render_output. Writes default to dry-run;
    AE stable IDs, matchName paths, key/shape indices zero-based; EGP control indices one-based.
    Inspect ae_capabilities(category='production') and docs/PRODUCTION.md for action options.
    """
    normalize_production(action, options, dry_run)
    require_enabled()
    if action not in READ_ACTIONS and not dry_run:
        authorize("destructive" if action == "export_mogrt" else "write", confirm=confirm)
    with bridge() as ae:
        return invoke_production(ae, action, options, dry_run)


@mcp.tool()
def ae_skills(project_dir: str | None = None, user_dir: str | None = None) -> dict[str, Any]:
    """Discover project/user/bundled Skill metadata and validation errors; no AE connection."""
    return discover_skills(project_dir, user_dir)


@mcp.tool()
def ae_skill(command: str, project_dir: str | None = None, user_dir: str | None = None,
             include_context: bool = True) -> dict[str, Any]:
    """Prepare /skill-name: versioned instructions, AE context and least-privilege tool schemas."""
    return prepare_skill(command, project_dir, user_dir, include_context)


@mcp.tool()
def ae_skill_execute(command: str, operations: list[dict[str, Any]], expected_sha256: str,
                     project_dir: str | None = None, user_dir: str | None = None,
                     confirm: bool = False, dry_run: bool = False,
                     fail_fast: bool = True) -> dict[str, Any]:
    """Execute a Skill-scoped plan; enforce hash, read_only, allowed_tools and global policy."""
    return execute_skill(command, operations, expected_sha256, project_dir, user_dir,
                         confirm, dry_run, fail_fast)


@mcp.tool()
def ae_skill_run(command: str, project_dir: str | None = None, user_dir: str | None = None,
                 options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run bundled pv-preflight/motion-review; findings include coverage and incomplete checks."""
    return run_skill(command, project_dir, user_dir, options)


@mcp.prompt()
def ae_skill_task(command: str, project_dir: str | None = None) -> str:
    """Load /skill-name as an Agent task with current AE context and scoped tools."""
    return json.dumps(prepare_skill(command, project_dir), ensure_ascii=False)


def _sync_script_timeout(timeout_ms: int) -> int:
    if timeout_ms > MAX_SYNC_SCRIPT_TIMEOUT_MS:
        raise ValueError(
            "Synchronous scripts are limited to 120000 ms. Use ae_submit with "
            "run_jsx (kwargs: code, timeout) for longer scripts, "
            "then poll ae_task. Create any checkpoint separately before submitting."
        )
    return max(5_000, timeout_ms)


def _connection_status() -> dict[str, Any]:
    status: dict[str, Any] = {"connected": False, "projectReadable": False}
    try:
        with bridge(fresh=True) as ae:
            status.update(ae.get_connection_info())
    except Exception as exc:  # Keep a live bridge distinct from project read failures.
        status["error"] = str(exc)
    return status


def _health_status() -> dict[str, Any]:
    enabled = is_enabled()
    connection = _connection_status()
    connected = connection["connected"]
    readable = connection["projectReadable"]
    state = ("disabled" if not enabled else "offline" if not connected
             else "project-unavailable" if not readable else "ready")
    return {
        "ok": enabled and connected and readable,
        "serviceReady": True,
        "bridgeReady": connected,
        "projectReadable": readable,
        "state": state,
        "serverVersion": __version__,
        "enabled": enabled,
        "approvalMode": approval_mode(),
        "bridge": connection,
    }


@mcp.tool()
def ae_recover_script_dialog(confirm: bool = False) -> dict[str, Any]:
    """Close a blocking AE script-error dialog without foreground UI automation."""
    require_enabled()
    authorize("write", confirm=confirm)
    return AEBridge.dismiss_blocking_script_dialog(confirm=confirm)


@mcp.tool()
def ae_ping() -> dict[str, Any]:
    """Check MCP safety state and the live native AE bridge connection."""
    return _health_status()


@mcp.tool()
def ae_status() -> dict[str, Any]:
    """Return concise MCP, bridge, and checkpoint configuration status."""
    return {
        **_health_status(),
        "killSwitchFile": str(kill_switch_path()),
        "methodCount": len(public_bridge_methods()),
    }


@mcp.tool()
def ae_native_status() -> dict[str, Any]:
    """Read native queue, running work and idle-hook timing via health only, even while AE is busy. Does not prove project readability or forcibly cancel running work."""
    with bridge(fresh=True) as ae:
        # The new bridge already fetched live health; do not fetch it twice.
        return ae._native_diagnostics_payload()


@mcp.tool()
def ae_native_snapshot(comp_id: int = 0, max_items: int = 500, max_layers: int = 500) -> dict[str, Any]:
    """One SDK dispatch for project/comp/layer structure. Uses stable IDs; comp_id=0 means most recent comp. No focus changes."""
    require_enabled()
    with bridge() as ae:
        return ae.get_native_snapshot(comp_id, max_items, max_layers)


@mcp.tool()
def ae_sample_property(layer_id: int, path: list[str | int], times: list[float],
                       comp_id: int = 0, pre_expression: bool = False) -> dict[str, Any]:
    """Sample a numeric/vector/color property at 1..2048 comp times in one SDK dispatch. Resolves matchName/zero-based path once."""
    require_enabled()
    with bridge() as ae:
        return ae.sample_native_property(layer_id, path, times, comp_id, pre_expression)


@mcp.tool()
def ae_sample_properties(properties: list[dict[str, Any]], times: list[float],
                         comp_id: int = 0, pre_expression: bool = False) -> dict[str, Any]:
    """One SDK dispatch for 1..64 {layer_id,path} properties at shared times; at most 4096 samples. No focus or playhead changes."""
    require_enabled()
    with bridge() as ae:
        return ae.sample_native_properties(properties, times, comp_id, pre_expression)


@mcp.tool()
def ae_footage_inventory(offset: int = 0, max_items: int = 500,
                         include_proxy: bool = True) -> dict[str, Any]:
    """Native main/proxy footage paths, signatures and AE missing flags. Paginate project items; first file only for sequences, no filesystem scan."""
    require_enabled()
    with bridge() as ae:
        return ae.get_native_footage_inventory(offset, max_items, include_proxy)


@mcp.tool()
def ae_native_keyframes(layer_id: int, path: list[str | int], comp_id: int = 0,
                         start_index: int = 0, max_keys: int = 1000) -> dict[str, Any]:
    """Read raw keyframe values, exact SDK rational times, interpolation enums, flags, temporal ease and spatial [in,out] tangents; zero-based paging. Ease influences are native fractions, not percent."""
    require_enabled()
    with bridge() as ae:
        return ae.get_native_keyframes(layer_id, path, comp_id, start_index, max_keys)


@mcp.tool()
def ae_set_native_keyframes(layer_id: int, path: list[str | int], keyframes: list[dict[str, Any]],
                             comp_id: int = 0, dry_run: bool = True,
                             undo_name: str = "AE2Claude Native Keyframes", confirm: bool = False, frame_policy: str = "snap") -> dict[str, Any]:
    """Snap seconds to integer frames or set frame_policy=strict to reject off-grid times. Verify writes. Bulk add/update 1..4096 sorted {time,value} keys with one SDK undo group. Defaults to dry-run. Existing keys at supplied times are updated; colors require RGBA. Does not change dimension separation or existing interpolation."""
    require_enabled()
    if not dry_run:
        authorize("write", confirm=confirm)
    with bridge() as ae:
        return ae.set_native_keyframes(layer_id, path, keyframes, comp_id, dry_run, undo_name, frame_policy)


@mcp.tool()
def ae_set_native_keyframe_ease(layer_id: int, path: list[str | int], keyframes: list[dict[str, Any]],
                                comp_id: int = 0, dry_run: bool = True,
                                undo_name: str = "AE2Claude Native Keyframe Ease", confirm: bool = False) -> dict[str, Any]:
    """Set manual Bezier ease in one undo group. Each {index,temporal_ease:[[inSpeed,inInfluence,outSpeed,outInfluence],...]}; index zero-based, native influences 0.001..1 fractions (not percent). Clears temporal auto/continuous flags; preserves time/value/spatial tangents. Rejects locked layers, roving keys, wrong dimensions before any mutation. Dry-run by default."""
    require_enabled()
    if not dry_run:
        authorize("write", confirm=confirm)
    with bridge() as ae:
        return ae.set_native_keyframe_ease(layer_id, path, keyframes, comp_id, dry_run, undo_name)


@mcp.tool()
def ae_set_native_layer_controls(changes: list[dict[str, Any]], comp_id: int = 0, dry_run: bool = True,
                                 undo_name: str = "AE2Claude Native Layer Controls", confirm: bool = False) -> dict[str, Any]:
    """Preflight and update 1..256 {layer_id,flags?,blend_mode?} in one undo group. Boolean flags: enabled,audio_active,effects_active,motion_blur,shy,solo,guide,adjustment. Blend: normal,add,multiply,screen,overlay,difference. Preserves track mattes; rejects locked layers. Dry-run by default."""
    require_enabled()
    if not dry_run:
        authorize("write", confirm=confirm)
    with bridge() as ae:
        return ae.set_native_layer_controls(changes, comp_id, dry_run, undo_name)


@mcp.tool()
def ae_layer_transforms(layer_ids: list[int], times: list[float], comp_id: int = 0) -> dict[str, Any]:
    """Read layer-to-world matrices including parents through AEGP. At most 64 layers/64 times and 1024 matrices; no focus/playhead changes."""
    require_enabled()
    with bridge() as ae:
        return ae.get_native_layer_transforms(layer_ids, times, comp_id)


@mcp.tool()
def ae_validate_expressions(max_properties: int = 5000, time_seconds: float | None = None,
                            max_errors: int = 50) -> dict[str, Any]:
    """Evaluate enabled expressions in the active comp and report errors with stable layer IDs/matchName paths. Read-only; bounded traversal, no saved changes."""
    require_enabled()
    with bridge() as ae:
        return ae.validate_expressions(max_properties, time_seconds, max_errors)


@mcp.tool()
def ae_diagnose() -> dict[str, Any]:
    """Run read-only checks across AE, the active project, comp, and bridge."""
    checks: list[dict[str, Any]] = []
    try:
        with bridge() as ae:
            version = ae.run_jsx("app.version")
            checks.append({"name": "bridge", "ok": True, "aeVersion": version})
            project = ae.project_info()
            checks.append({"name": "project", "ok": True, "value": project})
            comp = ae.comp_info()
            checks.append(
                {
                    "name": "activeComp",
                    "ok": bool(comp),
                    "value": comp or None,
                    "hint": None if comp else "Open a composition in After Effects",
                }
            )
    except Exception as exc:
        checks.append({"name": "bridge", "ok": False, "error": str(exc)})
    return {
        "ok": all(item["ok"] for item in checks),
        "serverVersion": __version__,
        "enabled": is_enabled(),
        "approvalMode": approval_mode(),
        "checks": checks,
    }


@mcp.tool()
def ae_instances() -> dict[str, Any]:
    """发现本机 AE 原生管道与旧版实例，按 PID 和会话去重。把所选 target 原样交给 ae_instance_batch。"""
    from .local_pipe import discover
    require_enabled()
    instances, unavailable = [], []
    discovered = discover()
    occupied = set()
    for item in discovered:
        pid, session = item["pid"], item["sessionId"]
        if item["port"]:
            occupied.add(item["port"])
        try:
            with AEBridge(pid=pid, expected_session=session) as ae:
                overview = ae.get_overview(0)
                target = {"pid":pid, "sessionId":session, "file":overview["project"]["file"]}
                instances.append({"target":target, "pid":pid, "port":item["port"], "sessionGuard":True,
                                  "transport":ae.health["transport"], "overview":overview})
        except Exception as exc:
            unavailable.append({"pid":pid, "error":str(exc)})
    for port in instance_ports():
        if port in occupied:
            continue
        try:
            with AEBridge(port=port) as ae:
                if ae.health.get("engine") != "PyShiftAE" or ae.health.get("port") != port:
                    raise ConnectionError("unexpected AE bridge")
                session = ae.health.get("sessionId")
                if not session:
                    raise ConnectionError("no AE session identity")
                overview = ae.get_overview(0)
                target = {"port": port, "sessionId": session, "file": overview["project"]["file"]}
                instances.append({"target": target, "pid": ae.health.get("pid"),
                                  "sessionGuard": bool(ae.health.get("features", {}).get("sessionGuard")),
                                  "overview": overview})
        except Exception as exc:
            unavailable.append({"port": port, "error": str(exc)})
    return {"ok": bool(instances), "instances": instances, "unavailable": unavailable}


@mcp.tool()
def ae_instance_batch(target: dict[str, Any], operations: list[dict[str, Any]],
                      dry_run: bool = False, confirm: bool = False, request_id: str | None = None) -> dict[str, Any]:
    """双开专用。Copy one ae_instances target. Stop on session or project change. Never fall back."""
    if not target:
        raise ValueError("choose an explicit ae_instances target")
    return execute_batch(operations, target=target, dry_run=dry_run, confirm=confirm, request_id=request_id)


@mcp.tool()
def ae_overview(layer_limit: int = 40) -> dict[str, Any]:
    """Read the default project, dirty state, comp and layers. For two Beta editors use ae_invoke with ae_instances then ae_instance_batch. layer_limit=0 skips layers."""
    require_enabled()
    layer_limit = 0 if layer_limit == 0 else max(1, min(layer_limit, 200))
    with bridge() as ae:
        return ae.get_overview(layer_limit)


@mcp.tool()
def ae_layers(offset: int = 0, limit: int = 100) -> dict[str, Any]:
    """List active-comp layers with explicit pagination."""
    require_enabled()
    offset = max(0, offset)
    limit = max(1, min(limit, 500))
    with bridge() as ae:
        return ae.get_layer_page(offset, limit)


@mcp.tool()
def ae_effects(
    query: str = "",
    category: str = "",
    include_hidden: bool = False,
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """Search AE's complete live effect catalog by name, matchName, or category."""
    require_enabled()
    with bridge() as ae:
        return ae.search_effects(
            query=query,
            category=category,
            include_hidden=include_hidden,
            offset=offset,
            limit=limit,
        )


@mcp.tool()
def ae_describe_effect(match_name: str) -> dict[str, Any]:
    """Inspect an installed effect's live property tree and default values."""
    require_enabled()
    with bridge() as ae:
        return ae.describe_effect(match_name)


@mcp.tool()
def ae_add_effect(
    layer_name: str,
    match_name: str,
    confirm: bool = False,
) -> dict[str, Any]:
    """Add an installed effect to a layer using its locale-independent matchName."""
    require_enabled()
    authorize("write", confirm=confirm)
    with bridge() as ae:
        result = ae.add_effect_by_match_name(layer_name, match_name)
    return {"ok": True, "layer": layer_name, **result}


@mcp.tool()
def ae_set_effect_property(
    layer_name: str,
    effect_index: int,
    property_match_name: str,
    value: Any,
    time_seconds: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Set a live effect property by matchName, optionally at a keyframe time."""
    require_enabled()
    authorize("write", confirm=confirm)
    with bridge() as ae:
        return ae.set_effect_property(
            layer_name,
            effect_index,
            property_match_name,
            value,
            at_time=time_seconds,
        )


@mcp.tool()
def ae_get_effect_property(
    layer_name: str,
    effect_index: int,
    property_match_name: str,
    time_seconds: float | None = None,
) -> dict[str, Any]:
    """Read a live effect property by matchName, optionally at a specific time."""
    require_enabled()
    with bridge() as ae:
        return ae.get_effect_property(
            layer_name,
            effect_index,
            property_match_name,
            at_time=time_seconds,
        )


@mcp.tool()
def ae_scripts(query: str = "", offset: int = 0, limit: int = 100) -> dict[str, Any]:
    """Search the bundled JSX library by name, description, note, or tag."""
    require_enabled()
    return search_scripts(query, offset=offset, limit=limit)


@mcp.tool()
def ae_run_script(
    script: str,
    mode: str = "default",
    timeout_ms: int = 60_000,
    confirm: bool = False,
) -> dict[str, Any]:
    """Run a registered JSX script synchronously (max 120 s); use ae_submit for longer work."""
    require_enabled()
    entry = resolve_script(script)
    authorize(entry["risk"], confirm=confirm)
    code = prepare_script(entry, mode)
    timeout_ms = _sync_script_timeout(timeout_ms)
    with bridge() as ae:
        raw_result = ae.run_jsx(code, timeout=timeout_ms)
    try:
        result = json.loads(raw_result)
    except (TypeError, json.JSONDecodeError):
        result = raw_result
    error = bridge_result_error("run_jsx", result)
    return {
        "ok": error is None,
        **({"error": error} if error is not None else {}),
        "script": entry["slug"],
        "name": entry["name"],
        "risk": entry["risk"],
        "mode": mode,
        "result": result,
        "capture": script_library.capture_success(code, result, "ae_run_script"),
    }


@mcp.tool()
def ae_methods() -> dict[str, Any]:
    """List every public native AEBridge method and its safety classification."""
    methods = public_bridge_methods()
    return {
        "ok": True,
        "count": len(methods),
        "methods": [
            {"name": name, "risk": classify_bridge_method(name)} for name in methods
        ],
    }


@mcp.tool()
def ae_capabilities(query: str = "", category: str = "") -> dict[str, Any]:
    """Discover self-describing Agent operations, schemas, risks, and limits."""
    return capabilities(query=query, category=category)


@mcp.tool()
def ae_inspect_properties(
    layer: Any,
    path: list[Any] | None = None,
    max_depth: int = 3,
    max_nodes: int = 512,
    backend: str = "auto",
) -> dict[str, Any]:
    """Inspect a layer's live AE property graph using stable matchName/index paths."""
    require_enabled()
    with bridge() as ae:
        return ae.inspect_properties(
            layer, path=path, max_depth=max_depth, max_nodes=max_nodes, backend=backend
        )


@mcp.tool()
def ae_get_property(
    layer: Any,
    path: list[Any],
    time_seconds: float | None = None,
    pre_expression: bool = False,
    backend: str = "auto",
) -> dict[str, Any]:
    """Read any scriptable AE property from a stable layer/path address."""
    require_enabled()
    with bridge() as ae:
        value = ae.get_property(
            layer, path, at_time=time_seconds,
            pre_expression=pre_expression, backend=backend
        )
    return {"ok": True, "layer": layer, "path": path, "value": value}


@mcp.tool()
def ae_set_property(
    layer: Any,
    path: list[Any],
    value: Any,
    time_seconds: float | None = None,
    undo_name: str = "AE2Claude Set Property",
    backend: str = "auto",
    confirm: bool = False,
) -> dict[str, Any]:
    """Set any scriptable AE property, optionally creating a keyframe."""
    require_enabled()
    authorize("write", confirm=confirm)
    with bridge() as ae:
        return ae.set_property(
            layer, path, value, at_time=time_seconds,
            undo_name=undo_name, backend=backend
        )


@mcp.tool()
def ae_property_batch(
    layer: Any,
    operations: list[dict[str, Any]],
    dry_run: bool = False,
    undo_name: str = "AE2Claude Property Batch",
    fail_fast: bool = True,
    backend: str = "auto",
    confirm: bool = False,
) -> dict[str, Any]:
    """Run up to 256 property reads/writes in one AE main-thread dispatch."""
    require_enabled()
    if any(str(item.get("action", "")).lower() == "set" for item in operations):
        authorize("write", confirm=confirm)
    with bridge() as ae:
        return ae.property_batch(
            layer, operations, dry_run=dry_run, undo_name=undo_name,
            fail_fast=fail_fast, backend=backend
        )


@mcp.tool()
def ae_batch(
    operations: list[dict[str, Any]],
    dry_run: bool = False,
    fail_fast: bool = True,
    confirm: bool = False,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Execute methods with $0.field references and per-method undo. Supply a unique request_id for durable write deduplication. Inspect ae_receipt after a disconnect."""
    return execute_batch(
        operations,
        dry_run=dry_run,
        fail_fast=fail_fast,
        confirm=confirm,
        request_id=request_id,
    )


@mcp.tool()
def ae_receipt(request_id: str) -> dict[str, Any]:
    """查询写入回执。Read a durable local result by request_id without contacting AE. Never replay unknown writes."""
    from .receipts import lookup
    require_enabled()
    return lookup(request_id)


@mcp.tool()
def ae_submit(
    operations: list[dict[str, Any]],
    dry_run: bool = False,
    fail_fast: bool = True,
    ttl_ms: int = 900_000,
    confirm: bool = False,
) -> dict[str, Any]:
    """Submit a durable-in-session AE task and return immediately for polling."""
    require_enabled()
    return JOBS.submit(
        operations,
        dry_run=dry_run,
        fail_fast=fail_fast,
        ttl_ms=ttl_ms,
        confirm=confirm,
    )


@mcp.tool()
def ae_task(task_id: str) -> dict[str, Any]:
    """Poll one background AE task and retrieve its terminal result."""
    return JOBS.get(task_id)


@mcp.tool()
def ae_tasks(limit: int = 50) -> dict[str, Any]:
    """List recent background AE tasks in the current MCP session."""
    return JOBS.list(limit=limit)


@mcp.tool()
def ae_cancel(task_id: str) -> dict[str, Any]:
    """Cooperatively cancel a queued task or stop it between AE operations."""
    return JOBS.cancel(task_id)


@mcp.tool()
def ae_events(after: int = 0, limit: int = 100, wait_ms: int = 0, host_after: int | None = None) -> dict[str, Any]:
    """Read cursor-based Agent events, optionally long-polling for 30 seconds."""
    if host_after is not None:
        require_enabled()
        with bridge() as ae:return ae.get_host_events(host_after)
    return EVENTS.read(after=after, limit=limit, wait_ms=wait_ms)


@mcp.tool()
def ae_call(
    method: str,
    args: list[Any] | None = None,
    kwargs: dict[str, Any] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Call any public AEBridge method; destructive calls require confirmation."""
    result = call_bridge_method(method, args, kwargs, confirm=confirm)
    error = bridge_result_error(method, result)
    response = {
        "ok": error is None,
        "method": method,
        "risk": classify_bridge_method(method),
        "result": result,
    }
    if not response["ok"]:
        response["error"] = error
        return response
    captured = script_library.capture_method(method, args or [], kwargs or {}, result)
    if captured is not None:
        response["capture"] = captured
    return response


@mcp.tool()
def ae_exec(
    code: str,
    checkpoint_label: str | None = None,
    timeout_ms: int = 60_000,
    confirm: bool = False,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Execute raw ExtendScript synchronously (max 120 s). For longer work use ae_submit with run_jsx. Always confirm-gated."""
    require_enabled()
    authorize("destructive", confirm=confirm)
    timeout_ms = _sync_script_timeout(timeout_ms)
    from .receipts import once
    return once(request_id, "script", [code,checkpoint_label,timeout_ms],
                lambda: _execute_jsx_once(code,checkpoint_label,timeout_ms))


def _execute_jsx_once(code, checkpoint_label, timeout_ms):
    with bridge() as ae:
        checkpoint = (
            protected_checkpoint(ae, checkpoint_label)
            if checkpoint_label is not None
            else None
        )
        script = code
        if checkpoint:
            source = json.dumps(checkpoint["sourceProjectPath"])
            revision = json.dumps(checkpoint["revision"])
            script = (
                f'if(!app.project.file || app.project.file.fsName!==new File({source}).fsName || '
                f'app.project.dirty!==false || app.project.revision!=={revision}) '
                'throw Error("project_changed_after_checkpoint");\n' + code
            )
        result = ae.run_jsx(script, timeout=timeout_ms)
    error = bridge_result_error("run_jsx", result)
    return {"ok": error is None, **({"error": error} if error is not None else {}),
            "checkpoint": checkpoint, "result": result,
            "capture": script_library.capture_success(code, result)}


def _image_result(metadata: dict[str, Any], previews: list[dict[str, Any]]) -> CallToolResult:
    metadata = {**metadata, "modelPreviews": previews}
    content = [TextContent(type="text", text=json.dumps(metadata, ensure_ascii=False))]
    for preview in previews:
        data = Path(preview["path"]).read_bytes()
        content.append(ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType=preview["mimeType"]))
    return CallToolResult(content=content, structuredContent=metadata)


def _review_result(metadata: dict[str, Any], paths: list[str]) -> CallToolResult:
    from .model_images import prepare_image
    return _image_result(metadata, [prepare_image(path) for path in paths])


@mcp.tool(structured_output=False)
def ae_capture_blocked_ui() -> CallToolResult:
    """Windows: inspect and capture AE modal dialogs only when they disable its main window.
    Independent of JSX; call after a modal/timeout, not on a timer. Normal AE returns no image.
    At most two complete dialog windows, bounded workers and WebP images. No clicks/keys,
    focus changes, project writes, whole-desktop capture, or automatic dismissal.
    Read the images: custom AE controls often expose no text. Partial/blank captures are
    reported; unsupported OS, minimized/locked sessions and hangs may prevent capture.
    """
    from .window_capture import capture_blocked
    from .previews import preview_root, prune_previews
    from .model_images import prepare_image
    require_enabled()
    metadata = capture_blocked(preview_root())
    previews = []
    for captured in metadata['captures']:
        if not captured.get('ok'):
            continue
        try:
            preview = prepare_image(captured['path'])
            preview.update(hwnd=captured['hwnd'], pid=captured['pid'])
            previews.append(preview)
        except (OSError, ValueError) as exc:
            captured.update(ok=False, reason='image_encoding_failed', error=str(exc)[:1000])
            metadata.update(ok=False, state='blocked_capture_incomplete')
    if metadata['captures']:
        prune_previews()
    return _image_result(metadata, previews)


@mcp.tool(structured_output=False)
def ae_prepare_image(path: str, crop: list[int] | None = None) -> CallToolResult:
    """Read a local still image as a bounded WebP (1600px long edge, <=750KB). Optional crop [left,top,right,bottom] uses EXIF-oriented source pixels. Source unchanged; works without AE."""
    from .model_images import prepare_image
    require_enabled()
    return _image_result({"ok": True}, [prepare_image(path, crop)])


@mcp.tool(structured_output=False)
def ae_preview_frames(
    times: list[float] | None = None, start: float | None = None,
    end: float | None = None, count: int = 6,
    max_width: int = 1600, grid_max_side: int = 1600, comp_id: int = 0,
    native: bool = False, downsample: int = 1, roi: list[int] | None = None,
    layer_id: int = 0, sampling: str | None = None, display: bool = False,
    purpose: str | None = "auto",
) -> CallToolResult:
    """Capture 1-16 frames. Use purpose=motion for automatic fast sampling, detail with [left,top,right,bottom] ROI for full-resolution pixels or source for full PNGs. Auto picks detail for ROI and motion for full compositions. Use null for the legacy manual mode."""
    from .frame_review import capture_frames
    require_enabled()
    sheets=[]
    if purpose == "auto":
        purpose = "detail" if roi else "motion"
    with bridge() as ae:
        result = capture_frames(ae, times=times, start=start, end=end, count=count,
                                max_width=max_width, grid_max_side=grid_max_side, comp_id=comp_id,
                                native=native,downsample=downsample,roi=roi,layer_id=layer_id,sampling=sampling,display=display,sheets=sheets,purpose=purpose)
    from .model_images import prepare_image
    return _image_result(result,[prepare_image(result["grid"]["path"],pixels=sheets[0])])


@mcp.tool(structured_output=False)
def ae_compare_frames(capture_a: str, index_a: int = 0, capture_b: str = "", index_b: int = 0,
                      threshold: int = 8, reference_path: str | None = None) -> CallToolResult:
    """Compare two captured frames (zero-based indices). Return A/B, red difference map and 8-bit preview-pixel metrics; refuse changed files or mismatched dimensions."""
    from .frame_review import compare_frames
    require_enabled()
    result = compare_frames(capture_a, index_a, capture_b, index_b, threshold, reference_path)
    return _review_result(result, [result["sideBySide"]["path"], result["diff"]["path"]])


@mcp.tool()
def ae_script_library(action: str = "search", query: str = "", status: str = "saved",
                      artifact_id: str = "", name: str = "", description: str = "",
                      tags: list[str] | None = None, verified: bool = False,
                      limit: int = 50, confirm: bool = False, parameters: dict | None = None) -> dict[str, Any]:
    """Search/inspect/save/archive captured JSX. Candidates are execution-success only; mark verified only after independent result validation. Saved scripts persist; candidates expire in 7 days (max 200). No execution here."""
    require_enabled()
    if action == "search":
        return script_library.search(query, status, limit)
    if action == "inspect":
        return {"ok": True, "script": script_library.get_script(artifact_id),"parameters":script_library.recipe_parameters(artifact_id)}
    if action in {"save", "archive"}:
        authorize("write", confirm=confirm)
        if action == "save":
            record=script_library.save(artifact_id, name, description, tags, verified)
            if parameters is not None:record["parameters"]=script_library.recipe_parameters(artifact_id,parameters)
            return record
        return script_library.archive(artifact_id)
    raise ValueError("action must be search, inspect, save or archive")


@mcp.tool()
def ae_replay_script(artifact_id: str, checkpoint_label: str | None = None,
                     timeout_ms: int = 60_000, confirm: bool = False, arguments: dict | None = None) -> dict[str, Any]:
    """Replay exact hash-checked JSX, always confirm-gated. Inspect code and validate current project assumptions first; never auto-retry uncertain failures."""
    require_enabled()
    authorize("destructive", confirm=confirm)
    record = script_library.get_script(artifact_id)
    if record["status"] == "archived":
        raise ValueError("Archived scripts cannot be replayed; save to restore first")
    result = ae_exec(script_library.bind_recipe(record,arguments), checkpoint_label, timeout_ms, confirm=confirm)
    if result["capture"].get("reason") != "script_reported_failure":
        try:
            script_library.record_use(artifact_id)
        except Exception:
            result["usageWarning"] = "Execution completed but usage counter was not updated; do not replay to repair metadata"
    return {**result, "artifactId": artifact_id}


@mcp.tool(structured_output=False)
def ae_preview_frame(
    time_seconds: float | None = None,
    max_width: int = 1600,
    comp_id: int = 0,
    native: bool = False,
    downsample: int = 1,
    roi: list[int] | None = None,
    layer_id: int = 0,
    display: bool = False,
) -> CallToolResult:
    """Return one capture at the requested comp/time. Native previews support layer, ROI, downsample and AE view conversion."""
    from .frame_review import single_capture, review_times
    from .previews import batch_preview

    require_enabled()
    with bridge() as ae:
        if not any((comp_id, native, roi, layer_id, display, downsample != 1)):
            frame = render_preview(ae, time_seconds, max_width=max_width)
        else:
            if not 320 <= max_width <= 4096 or comp_id < 0:
                raise ValueError("Invalid composition ID or preview width")
            if time_seconds is None:
                target = json.dumps(comp_id, allow_nan=False)
                comp_id, time_seconds = json.loads(ae.run_jsx(
                    "(function(id){var c=id?app.project.itemByID(id):app.project.activeItem;"
                    "if(!(c instanceof CompItem))throw Error('no_target_comp');"
                    "return JSON.stringify([c.id,c.time]);})(" + target + ")"
                ))
            times = review_times([time_seconds], None, None, 1)
            frame, = batch_preview(ae, times, comp_id=comp_id, max_width=max_width,
                                   native=native, downsample=downsample, roi=roi,
                                   layer_id=layer_id, display=display)
        metadata = single_capture(frame)
    return _review_result(metadata, [metadata["path"]])


from .authoring import Actions

@mcp.tool()
def ae_apply_plan(comp_id: int, operations: list[dict], dry_run: bool = True,
                  expected: dict | None = None, undo_name: str = "AE2Claude", confirm: bool = False,
                  request_id: str | None = None) -> dict:
    """Create layers and curves across one comp in one undo group. Named @refs, integer frames, AE ease in percent. Pass snapshot.expected to detect concurrent changes."""
    from .authoring import apply, plan_risk
    require_enabled()
    items=[o.model_dump() if hasattr(o,"model_dump") else o for o in operations]
    if not dry_run:
        authorize(plan_risk(items),confirm=confirm)
    from .receipts import once
    def run():
        with bridge() as ae:
            return apply(ae,comp_id,items,dry_run,expected,undo_name)
    return once(None if dry_run else request_id, "apply_plan", [comp_id, items, expected, undo_name], run)


@mcp.tool(structured_output=False)
def ae_edit_shot(comp_id: int, operations: list[dict], dry_run: bool = True,
                 expected: dict | None = None, frames: list[int] | None = None,
                 roi: list[int] | None = None, save_current_aep: bool = False,
                 undo_name: str = "AE2Claude Shot", confirm: bool = False,
                 watches: list[dict] | None = None, request_id: str | None = None) -> CallToolResult:
    """Edit a saved comp in one undo group with checkpoint, full work area and A/B grids. Preflight returns expected. Optional 1..8 frame numbers or source-pixel ROI. Supply watches as in ae_watch_impact to check protected frames. Supply a unique request_id and query ae_receipt on disconnect. Saving dirty edits requires consent."""
    from .shot import edit_shot
    result = edit_shot(comp_id, operations, dry_run=dry_run, expected=expected, frames=frames, roi=roi,
                       save_current_aep=save_current_aep, undo_name=undo_name, confirm=confirm,
                       watches=watches, request_id=request_id)
    try:
        return _review_result(result, [result[k]["grid"] for k in ("before","after") if k in result])
    except Exception as exc:
        return _image_result({**result, "imageWarning": str(exc)}, [])


@mcp.tool()
def ae_watch_impact(comp_id: int, watches: list[dict], threshold: int = 3, dry_run: bool = False) -> dict:
    """List downstream comps and sample full frames before editing. Each watch has comp_id, increasing zero-based frames, expect (change, unchanged, observe) and optional allowed regions [[left,top,right,bottom]] with exclusive ends. Dry run lists coverage only."""
    from . import impact
    require_enabled()
    with bridge() as ae:
        return impact.plan(ae, comp_id, watches) if dry_run else impact.capture(ae, comp_id, watches, threshold)


@mcp.tool()
def ae_verify_impact(baseline: str) -> dict:
    """Check the same project against ae_watch_impact. Report out-of-region changes, unstable pixels and unobserved compositions. Never replay writes."""
    from . import impact
    require_enabled()
    with bridge() as ae:
        return impact.compare(ae, baseline)


@mcp.tool()
def ae_rehearse_edit(source: dict, blank: dict, comp_id: int, operations: list[dict],
                     dry_run: bool = True, expected: dict | None = None,
                     request_id: str | None = None, confirm: bool = False,
                     watches: list[dict] | None = None) -> dict:
    """Preflight a plan with two ae_instances targets of identical AE version. Apply only to a disposable copy in the empty peer using expected, confirm=true and unique request_id. Leave both instances open. Dirty sources require native copy support. Optional watches as in ae_watch_impact."""
    from .rehearsal import rehearse
    return rehearse(source, blank, comp_id, operations, dry_run=dry_run, expected=expected,
                    request_id=request_id, confirm=confirm, watches=watches)


@mcp.tool()
def ae_snapshot_diff(comp_id: int = 0, watch: list[dict] | None = None,
                     since_snapshot_id: str | None = None) -> dict:
    """Inspect selection, project revision, layers and watched properties. Compare with a previous snapshot ID from this server."""
    from .authoring import snapshot
    require_enabled()
    with bridge() as ae:
        return snapshot(ae,comp_id,watch,since_snapshot_id)


@mcp.tool()
def ae_checkpoint(label: str = "MCP checkpoint", confirm: bool = False, save_current_aep: bool = False) -> dict[str, Any]:
    """Back up the saved AEP. Explicit save_current_aep also persists unsaved edits."""
    require_enabled()
    authorize("write", confirm=confirm)
    with bridge() as ae:
        return create_checkpoint(ae, label, save_current_aep=save_current_aep)


@mcp.tool()
def ae_checkpoints(limit: int = 20) -> dict[str, Any]:
    """List checkpoints belonging to the currently open saved project."""
    require_enabled()
    with bridge() as ae:
        return list_checkpoints(ae, limit=limit)


@mcp.tool()
def ae_revert(checkpoint_id: str, confirm: bool = False) -> dict[str, Any]:
    """Destructively restore a checkpoint over the original AEP and reopen it."""
    require_enabled()
    authorize("destructive", confirm=confirm)
    with bridge() as ae:
        return revert_checkpoint(ae, checkpoint_id)


@mcp.tool()
def ae_set_enabled(enabled: bool) -> dict[str, Any]:
    """Enable or disable all MCP-driven AE operations through a local kill switch."""
    path = set_enabled(enabled)
    return {"ok": True, "enabled": is_enabled(), "killSwitchFile": str(path)}


@mcp.tool()
def ae_mobar_help(query: str = "") -> dict:
    """Search MoBar User Panel 2 commands offline. An exact ID returns options, scope and a runnable example."""
    return mobar.help_for(query)


@mcp.tool()
def ae_mobar_context() -> dict:
    """Return active composition and selected layer IDs, properties and keys for Panel 2 commands."""
    return mobar.context()


@mcp.tool()
def ae_mobar_select(comp_id: int, layer_ids: list[int], properties: list[dict] | None = None,
                    dry_run: bool = False, confirm: bool = False) -> dict:
    """Select by active comp ID and exact layer IDs. Properties take layer_id, path (match names or 1-based indices) and optional 1-based keys. Empty layers clear selection."""
    return mobar.select(comp_id, layer_ids, properties, dry_run, confirm)


for panel_command in mobar.manifest()["commands"]:
    mcp.tool()(make_tool(panel_command))

for analysis_action in inspection.ACTIONS:
    mcp.tool(structured_output=False)(inspection.make_tool(analysis_action, _review_result))


@mcp.tool()
async def ae_tools(query: str = "") -> dict:
    """Search actions and MoBar help by Chinese name or ID, e.g. 效果、光流、依赖、音频、局部恢复. Exact name returns the full schema. Use ae_invoke to run."""
    values=await FastMCP.list_tools(mcp)
    panel_matches = {mobar.tool_name(e) for e in mobar.manifest()["commands"] if query and mobar.matches(e, query)}
    panel_matches.update("ae_"+name for name,(_,_,help_text) in inspection.ACTIONS.items()
                         if query and query.casefold() in help_text.casefold())
    if query in ("ae_apply_plan","ae_edit_shot","ae_rehearse_edit"):
        from pydantic import TypeAdapter
        schema=TypeAdapter(Actions).json_schema()
        entry=next(v for v in values if v.name==query)
        entry.inputSchema=dict(entry.inputSchema)
        entry.inputSchema["properties"]=dict(entry.inputSchema["properties"],operations={k:v for k,v in schema.items() if k!="$defs"})
        entry.inputSchema["$defs"]=schema["$defs"]
    return {"tools":[{"name":v.name,"description":v.description,**({"inputSchema":v.inputSchema} if v.name==query else {})}
                     for v in values if query.lower() in v.name.lower() or v.name in panel_matches]}


@mcp.tool(structured_output=False)
async def ae_invoke(name: str, arguments: dict) -> CallToolResult:
    """Invoke a discovered action with its normal authorization, validation and image response."""
    if name=="ae_invoke":raise ValueError("recursive invocation")
    result=await mcp.call_tool(name,arguments)
    if isinstance(result,CallToolResult):return result
    if isinstance(result,tuple):return CallToolResult(content=result[0],structuredContent=result[1])
    if isinstance(result,dict):return CallToolResult(content=[TextContent(type="text",text=json.dumps(result,ensure_ascii=False))],structuredContent=result)
    return CallToolResult(content=list(result))


@mcp.resource("ae2claude://capabilities")
def capability_resource() -> str:
    return json.dumps(capabilities(),ensure_ascii=False)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
