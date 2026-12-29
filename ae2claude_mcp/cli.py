"""Structured AE2Claude CLI generated from the Agent capability model."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from ae_bridge import AEBridge, JSXExecutionError

from . import __version__
from .agent_runtime import execute_batch
from .capabilities import capabilities
from .runtime import authorize, bridge, bridge_result_error, call_bridge_method, require_enabled


def _json_value(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"invalid JSON: {exc.msg}") from exc


def _layer_ref(value: str) -> Any:
    if value.startswith("id:"):
        return {"id": int(value[3:])}
    if value.startswith("index:"):
        return {"index": int(value[6:])}
    if value.startswith("name:"):
        return {"name": value[5:]}
    try:
        return int(value)
    except ValueError:
        return value


def _read_json_document(path: str) -> Any:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    return json.loads(text)


def _emit(value: Any, output_format: str) -> None:
    if output_format == "json":
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    elif output_format == "ndjson":
        items = value if isinstance(value, list) else [value]
        for item in items:
            print(json.dumps(item, ensure_ascii=False, default=str))
    elif isinstance(value, str):
        print(value)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ae2claude",
        description="Structured Agent CLI for the running After Effects instance.",
    )
    parser.add_argument("--version", action="version", version=f"ae2claude {__version__}")
    parser.add_argument("--format", choices=("json", "text", "ndjson"), default="json")
    route = parser.add_mutually_exclusive_group()
    route.add_argument("--port", type=int, default=None)
    route.add_argument("--pid", type=int, default=None, help="AE process from instances")
    parser.add_argument("--timeout", type=int, default=None, help="bridge timeout in seconds")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("instances", help="discover AE processes and session-pinned targets")
    receipt = sub.add_parser("receipt", help="read the result of a previous write without opening AE")
    receipt.add_argument("request_id")
    analysis = sub.add_parser("analyze", help="5.5 analysis, history and controlled property recovery")
    analysis.add_argument("action", nargs="?", help="omit for the offline action catalog")
    analysis.add_argument("file", nargs="?", help="JSON options file, or - for stdin")
    analysis.add_argument("--options", type=_json_value, help="inline JSON object")
    analysis.add_argument("--schema", action="store_true", help="show input schema without starting AE")
    analysis.add_argument("--no-panel", action="store_true", help="skip local UXP review packet")
    analysis.add_argument("--apply", action="store_true", help="restore selected properties after preflight")
    analysis.add_argument("--confirm", action="store_true")

    from .mobar_surface import add_cli
    add_cli(sub)
    shot = sub.add_parser("edit-shot", help="checkpoint, edit, verify and compare one saved composition")
    shot.add_argument("file", help="JSON shot plan or - for stdin")
    shot.add_argument("--apply", action="store_true", help="perform the edit; default is preflight")
    shot.add_argument("--save-current-aep", action="store_true")
    shot.add_argument("--confirm", action="store_true")
    sub.add_parser("status", help="live bridge, project, and comp status")

    skills = sub.add_parser("skills", help="discover versioned Skill metadata without contacting AE")
    skills.add_argument("--project-dir", default=None)
    skills.add_argument("--user-dir", default=None, help="directory directly containing user Skill folders")
    skill = sub.add_parser("skill", help="prepare /skill-name for an Agent, run a bundled check, or execute a scoped plan")
    skill.add_argument("skill_command", help="Skill name or /skill-name followed by request text")
    skill.add_argument("--project-dir", default=None)
    skill.add_argument("--user-dir", default=None)
    mode = skill.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="run a bundled read-only check")
    mode.add_argument("--execute", metavar="FILE", help="Agent operations JSON, or - for stdin")
    skill.add_argument("--expected-sha256", default=None, help="hash returned by Skill preparation")
    skill.add_argument("--offline", action="store_true", help="prepare without reading AE context")
    skill.add_argument("--options", type=_json_value, default={})
    skill.add_argument("--dry-run", action="store_true")
    skill.add_argument("--confirm", action="store_true")

    recover = sub.add_parser("recover-modal", help="close a blocking AE script-error dialog")
    recover.add_argument("--confirm", action="store_true")

    cap = sub.add_parser("capabilities", aliases=["methods"], help="search operation schemas")
    cap.add_argument("query", nargs="?", default="")
    cap.add_argument("--category", default="")

    inspect_parser = sub.add_parser("inspect", help="inspect a layer property graph")
    inspect_parser.add_argument("--layer", required=True, type=_layer_ref)
    inspect_parser.add_argument("--path", type=_json_value, default=[])
    inspect_parser.add_argument("--depth", type=int, default=3)
    inspect_parser.add_argument("--max-nodes", type=int, default=512)
    inspect_parser.add_argument("--backend", choices=("auto", "native", "jsx"), default="auto")

    get_parser = sub.add_parser("get", help="read one property by matchName path")
    get_parser.add_argument("--layer", required=True, type=_layer_ref)
    get_parser.add_argument("--path", required=True, type=_json_value)
    get_parser.add_argument("--time", type=float, default=None)
    get_parser.add_argument("--pre-expression", action="store_true")
    get_parser.add_argument("--backend", choices=("auto", "native", "jsx"), default="auto")

    set_parser = sub.add_parser("set", help="set one property or keyframe")
    set_parser.add_argument("--layer", required=True, type=_layer_ref)
    set_parser.add_argument("--path", required=True, type=_json_value)
    set_parser.add_argument("--value", required=True, type=_json_value)
    set_parser.add_argument("--time", type=float, default=None)
    set_parser.add_argument("--undo-name", default="AE2Claude CLI Set Property")
    set_parser.add_argument("--backend", choices=("auto", "native", "jsx"), default="auto")
    set_parser.add_argument("--confirm", action="store_true")

    prop_batch = sub.add_parser("property-batch", help="one-dispatch property plan from JSON")
    prop_batch.add_argument("file", help="JSON operations file, or - for stdin")
    prop_batch.add_argument("--layer", required=True, type=_layer_ref)
    prop_batch.add_argument("--dry-run", action="store_true")
    prop_batch.add_argument("--undo-name", default="AE2Claude CLI Property Batch")
    prop_batch.add_argument("--keep-going", action="store_true")
    prop_batch.add_argument("--backend", choices=("auto", "native", "jsx"), default="auto")
    prop_batch.add_argument("--confirm", action="store_true")

    batch = sub.add_parser("batch", help="method-call plan with $0.field references")
    batch.add_argument("file", help="JSON operations file, or - for stdin")
    batch.add_argument("--dry-run", action="store_true")
    batch.add_argument("--keep-going", action="store_true")
    batch.add_argument("--confirm", action="store_true")
    batch.add_argument("--request-id", default=None)
    batch.add_argument("--target", type=_json_value, help="target object from instances")

    call = sub.add_parser("call", help="invoke one self-described bridge method")
    call.add_argument("method")
    call.add_argument("--args", type=_json_value, default=[])
    call.add_argument("--kwargs", type=_json_value, default={})
    call.add_argument("--confirm", action="store_true")

    jsx = sub.add_parser("jsx", help="execute raw ExtendScript from text or stdin")
    jsx.add_argument("code", nargs="?", default=None)
    jsx.add_argument("--confirm", action="store_true")

    return parser


def dispatch(args: argparse.Namespace) -> Any:
    if args.port is not None:
        os.environ.pop("AE2CLAUDE_PID", None)
        os.environ["AE2CLAUDE_PORT"] = str(args.port)
    if getattr(args,"pid",None) is not None:
        os.environ["AE2CLAUDE_PID"] = str(args.pid)
    if args.timeout is not None:
        os.environ["AE2CLAUDE_TIMEOUT"] = str(args.timeout)

    if args.command == "instances":
        from .server import ae_instances
        return ae_instances()
    if args.command == "receipt":
        from .receipts import lookup
        require_enabled()
        return lookup(args.request_id)
    if args.command == "analyze":
        from .inspection.api import catalog, run
        if not args.action or args.schema:
            return catalog(args.action)
        if args.options is not None and args.file:
            raise ValueError("choose an options file or --options")
        values = _read_json_document(args.file) if args.file else args.options
        if values is None:
            values = {}
        if not isinstance(values, dict):
            raise ValueError("expected an options object")
        if args.action == "restore_properties":
            if "confirm" in values or "dry_run" in values:
                raise ValueError("use --apply --confirm explicitly for property restoration")
            values.update(dry_run=not args.apply, confirm=args.confirm)
        elif args.apply or args.confirm:
            raise ValueError("apply/confirm only apply to restore_properties")
        return run(args.action, values, panel=not args.no_panel)
    if args.command in {"help", "mobar"}:
        from .mobar_surface import dispatch_cli
        return dispatch_cli(args)
    if args.command in {"capabilities", "methods"}:
        return capabilities(query=args.query, category=args.category)
    if args.command == "skills":
        from .skills import discover_skills
        return discover_skills(args.project_dir, args.user_dir)
    if args.command == "skill":
        from .skills import execute_skill, prepare_skill, run_skill
        if args.run:
            return run_skill(args.skill_command, args.project_dir, args.user_dir, args.options)
        if args.execute:
            if not args.expected_sha256:
                raise ValueError("--execute requires --expected-sha256 from Skill preparation")
            return execute_skill(args.skill_command, _read_json_document(args.execute),
                                 args.expected_sha256, args.project_dir, args.user_dir,
                                 confirm=args.confirm, dry_run=args.dry_run)
        return prepare_skill(args.skill_command, args.project_dir, args.user_dir,
                             include_context=not args.offline)
    if args.command == "edit-shot":
        from .shot import edit_shot
        plan = _read_json_document(args.file)
        return edit_shot(**plan, dry_run=not args.apply, save_current_aep=args.save_current_aep, confirm=args.confirm)
    if args.command == "batch":
        target = getattr(args,"target",None)
        if target is not None and (not target or args.port is not None or getattr(args,"pid",None) is not None):
            raise ValueError("use only one explicit target from instances")
        return execute_batch(
            _read_json_document(args.file),
            dry_run=args.dry_run,
            fail_fast=not args.keep_going,
            confirm=args.confirm,
            request_id=args.request_id,
            target=target,
        )
    if args.command == "call":
        result = call_bridge_method(
            args.method, args.args, args.kwargs, confirm=args.confirm
        )
        error = bridge_result_error(args.method, result)
        return {"ok": error is None, "method": args.method, "result": result,
                **({"error": error} if error is not None else {})}
    if args.command == "recover-modal":
        require_enabled()
        authorize("write", confirm=args.confirm)
        return AEBridge.dismiss_blocking_script_dialog(confirm=args.confirm)

    require_enabled()
    with bridge() as ae:
        if args.command == "status":
            return {
                "ok": True,
                "version": __version__,
                "health": ae.health,
                "project": ae.project_info(),
                "comp": ae.comp_info() or None,
            }
        if args.command == "inspect":
            return ae.inspect_properties(
                args.layer, args.path or None, args.depth, args.max_nodes, args.backend
            )
        if args.command == "get":
            value = ae.get_property(
                args.layer, args.path, args.time, args.pre_expression, args.backend
            )
            return {"ok": True, "value": value}
        if args.command == "set":
            authorize("write", confirm=args.confirm)
            return ae.set_property(
                args.layer, args.path, args.value, args.time, args.undo_name, args.backend
            )
        if args.command == "property-batch":
            operations = _read_json_document(args.file)
            if any(str(item.get("action", "")).lower() == "set" for item in operations):
                authorize("write", confirm=args.confirm)
            return ae.property_batch(
                args.layer,
                operations,
                args.dry_run,
                args.undo_name,
                not args.keep_going,
                args.backend,
            )
        if args.command == "jsx":
            authorize("destructive", confirm=args.confirm)
            code = args.code if args.code is not None else sys.stdin.read()
            result = ae.run_jsx(code)
            error = bridge_result_error("run_jsx", result)
            return {"ok": error is None, "result": result,
                    **({"error": error} if error is not None else {})}
    raise RuntimeError(f"unsupported command: {args.command}")


def main() -> None:
    # Programs consuming CLI output receive UTF-8 on every Windows locale.
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "help" and args.topic is None:
        parser.print_help()
        return
    try:
        result = dispatch(args)
        _emit(result, args.format)
        if isinstance(result, dict) and result.get("ok") is False:
            raise SystemExit(4)
    except (ConnectionError, TimeoutError) as exc:
        _emit({"ok": False, "error": str(exc), "kind": "connection"}, args.format)
        raise SystemExit(3) from exc
    except JSXExecutionError as exc:
        _emit(exc.payload, args.format)
        raise SystemExit(4) from exc
    except Exception as exc:
        _emit({"ok": False, "error": str(exc), "kind": "operation"}, args.format)
        raise SystemExit(4) from exc


if __name__ == "__main__":
    main()
