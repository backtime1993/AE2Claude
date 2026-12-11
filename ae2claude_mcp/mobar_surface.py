"""Generate CLI and MCP command signatures from the same reviewed manifest."""

import inspect
from typing import Literal

from . import mobar


def add_cli(sub):
    top = sub.add_parser(
        "help", help="help mobar [command or keyword] — offline Agent command help"
    )
    top.add_argument("topic", choices=["mobar"], nargs="?")
    top.add_argument("query", nargs="*", default=[])
    root = sub.add_parser(
        "mobar", help="MoBar User Panel 2 commands; use mobar help to search"
    )
    actions = root.add_subparsers(dest="panel_command", required=True)
    help_cmd = actions.add_parser(
        "help", help="search command names, effects, and selection requirements offline"
    )
    help_cmd.add_argument("query", nargs="*", default=[])
    actions.add_parser(
        "context",
        help="read active composition, selected layers, properties and keyframes",
    )
    select = actions.add_parser(
        "select", help="select layers, properties and keyframes by stable IDs"
    )
    select.add_argument("--comp-id", type=int, required=True)
    select.add_argument("--layer-ids", type=int, nargs="*", required=True)
    from .cli import _json_value

    select.add_argument(
        "--properties",
        type=_json_value,
        help="array of {layer_id,path,keys}; key indices start at 1",
    )
    select.add_argument("--dry-run", action="store_true")
    select.add_argument("--confirm", action="store_true")
    for e in mobar.manifest()["commands"]:
        p = actions.add_parser(
            e["id"],
            help=e["name"],
            description=e["description"] + " " + mobar.SCOPES[e["scope"]],
        )
        p.add_argument("--mode", choices=e["modes"], default=e["modes"][0])
        p.add_argument(
            "--dry-run", action="store_true", help="inspect targets without executing"
        )
        p.add_argument(
            "--confirm",
            action="store_true",
            help="use the bridge's normal write authorization",
        )
        p.add_argument("--expected-guard", help="guard from context or dry-run; required for properties and keys")
        p.add_argument("--expected-comp-id", type=int)
        p.add_argument(
            "--expected-layer-ids",
            nargs="*",
            type=int,
            help="require exactly this layer selection",
        )
        if e["scope"] == "wide":
            p.add_argument(
                "--whole-comp",
                action="store_true",
                help="allow whole-comp scope with no selection",
            )
        param = mobar.PARAMETERS.get(e["id"])
        if param:
            key, desc, _ = param
            p.add_argument(
                "--" + key.replace("_", "-"),
                type=float if key == "value" else int,
                required=key != "count",
                default=1 if key == "count" else None,
                help=desc,
            )


def dispatch_cli(args):
    if args.command == "help" or args.panel_command == "help":
        return mobar.help_for(" ".join(args.query))
    if args.panel_command == "context":
        return mobar.context()
    options = {
        k: v
        for k, v in vars(args).items()
        if k not in {"command", "panel_command", "port", "timeout", "format"}
    }
    if args.panel_command == "select":
        return mobar.select(**options)
    return mobar.execute(args.panel_command, **options)


def make_tool(entry):
    def run(**arguments):
        return mobar.execute(entry["id"], **arguments)

    # FastMCP derives its wire schema from the signature. Keep optional controls
    # specific to the command, so discovery cannot suggest unsupported options.
    P = inspect.Parameter
    params = [
        P(
            "mode",
            P.KEYWORD_ONLY,
            default=entry["modes"][0],
            annotation=Literal[tuple(entry["modes"])],
        )
    ]
    for name, annotation, default in (
        ("expected_guard", str | None, None),
        ("expected_comp_id", int | None, None),
        ("expected_layer_ids", list[int] | None, None),
        ("dry_run", bool, False),
        ("confirm", bool, False),
    ):
        params.append(P(name, P.KEYWORD_ONLY, annotation=annotation, default=default))
    if entry["scope"] == "wide":
        params.append(P("whole_comp", P.KEYWORD_ONLY, annotation=bool, default=False))
    param = mobar.PARAMETERS.get(entry["id"])
    if param:
        key = param[0]
        params.append(
            P(
                key,
                P.KEYWORD_ONLY,
                annotation=float if key == "value" else int,
                default=1 if key == "count" else P.empty,
            )
        )
    run.__signature__ = inspect.Signature(params, return_annotation=dict)
    run.__name__ = mobar.tool_name(entry)
    run.__doc__ = (
        entry["name"] + "。" + entry["description"] + " " + mobar.SCOPES[entry["scope"]]
        + " 预检取得 guard 后以 expected_guard 原样传回，属性与关键帧命令必填。"
    )
    return run
