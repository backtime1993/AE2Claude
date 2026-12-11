"""Headless commands adapted from the reviewed MoBar User Panel 2."""

from __future__ import annotations

import hashlib
import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import catalog
from .runtime import authorize, bridge, require_enabled

ROOT = Path(__file__).with_name("panel2")
SCOPES = {
    "project": "当前工程；操作可能涉及多个合成和项目文件夹。",
    "comp": "当前活动合成。",
    "optional": "当前合成，可使用当前选择；无选择时按描述执行。",
    "layers": "当前合成中至少选中一个图层。",
    "pair": "当前合成中至少选中两个图层。",
    "property": "在当前合成中选中可处理的属性。",
    "keys": "在当前合成中选中关键帧本身。",
    "wide": "处理所选层或属性；无选择时必须显式允许整个活动合成。",
}
PARAMETERS = {
    "shift-keys": ("frames", "整数位移帧数，可为负数。", 3),
    "copy-layers-to-comp": ("target_comp_id", "粘贴目标合成的稳定 ID。", 2),
    "select-puppet-pins": ("count", "每个网格选择或排除的点数，默认 1。", 1),
    "z-position": ("value", "设置或偏移的位置，单位为像素，可为负数。", 100),
}


@lru_cache(maxsize=1)
def manifest() -> dict:
    return json.loads((ROOT / "manifest.json").read_text("utf-8"))


def tool_name(entry: dict) -> str:
    return "ae_mobar_" + entry["id"].replace("-", "_")


def matches(entry: dict, query: str) -> bool:
    text = " ".join(
        (
            entry["id"],
            entry["name"],
            entry["description"],
            tool_name(entry),
            str(entry["panel_id"]),
        )
    ).casefold()
    return all(word in text for word in query.strip().casefold().split())


def help_for(query: str = "") -> dict:
    query = query.strip()
    helpers = {
        "context": {
            "name": "ae_mobar_context",
            "description": "回读合成 ID、所选图层 ID、属性路径与关键帧。",
            "arguments": {},
        },
        "select": {
            "name": "ae_mobar_select",
            "description": "按合成与图层 ID 选中图层、属性和关键帧。path 使用 match name 或从 1 开始的索引，keys 为从 1 开始的关键帧序号。",
            "arguments": {
                "comp_id": 1,
                "layer_ids": [2],
                "properties": [
                    {
                        "layer_id": 2,
                        "path": ["ADBE Transform Group", "ADBE Opacity"],
                        "keys": [1],
                    }
                ],
                "dry_run": True,
            },
        },
    }
    for key, helper in helpers.items():
        if query in (key, helper["name"]):
            return {"command": key, **helper}
    data = manifest()
    rows = [e for e in data["commands"] if matches(e, query)]
    exact = next(
        (
            e
            for e in rows
            if query in (e["id"], e["name"], tool_name(e), str(e["panel_id"]))
        ),
        None,
    )
    if exact:
        args = {"mode": exact["modes"][0]}
        info = {
            "mode": exact["modes"],
            "expected_guard": "传入预检或 context 返回的 guard。按属性或关键帧操作必须传入，切换工程、选区或时间后重新预检。",
            "expected_comp_id": "可选。执行前核对活动合成 ID。",
            "expected_layer_ids": "可选。必须与当前所选层 ID 集合完全一致。",
            "dry_run": "仅回读目标并检查前置条件。",
            "confirm": "沿用桥接写入授权设置。",
        }
        if exact["scope"] == "wide":
            info["whole_comp"] = "无选择且确需处理整个合成时传 true。"
        param = PARAMETERS.get(exact["id"])
        if param:
            info[param[0]] = param[1]
            args[param[0]] = param[2]
        return {
            "command": exact["id"],
            "panel_id": exact["panel_id"],
            "name": exact["name"],
            "description": exact["description"],
            "requires": SCOPES[exact["scope"]],
            "risk": exact["risk"],
            "parameters": info,
            "dependency": exact.get("dependency") or (
                "当前用户已审阅版本的 MoBar User Panel 2 预设" if "local_sha256" in exact else "桥接内置"
            ),
            "example": {
                "name": tool_name(exact),
                "arguments": {**args, "dry_run": True},
            },
            "cli": "ae2claude mobar "
            + exact["id"]
            + " --dry-run"
            + (
                " --" + param[0].replace("_", "-") + " " + str(param[2])
                if param
                else ""
            ),
        }
    return {
        "query": query,
        "total": len(rows),
        "commands": [
            {k: e[k] for k in ("id", "name", "description", "risk")} for e in rows
        ],
        "manual": [
            e
            for e in data["manual"]
            if not query or query.casefold() in e["name"].casefold()
        ],
        "usage": "用精确 ID 查询参数和调用示例。ae_mobar_context 回读目标，ae_mobar_select 按图层 ID、属性路径及关键帧选择。",
        "helpers": list(helpers.values()) if not query else [],
        "panelDividers": data["dividers"],
    }


def _source(entry: dict) -> str:
    if "local_sha256" in entry:
        settings = (
            Path(os.environ.get("APPDATA", str(Path.home())))
            / "MoBar"
            / "settings-v2.json"
        )
        if not settings.is_file():
            raise ValueError("local_mobar_preset_missing")
        panels = json.loads(settings.read_text("utf-8-sig"))["userPanels"]
        sources = [
            i["command"]
            for p in panels
            if p.get("name") == "User Panel - 2"
            for i in p["items"]
            if str(i.get("id")) == str(entry["panel_id"])
            and i.get("type") == "scriptlet"
        ]
        if len(sources) != 1:
            raise ValueError("local_mobar_preset_missing_or_ambiguous")
        code = sources[0]
        if code.startswith('"'):
            code = json.loads(code)
        code = code.replace("\r\n", "\n").replace("\r", "\n").strip()
        if hashlib.sha256(code.encode()).hexdigest() != entry["local_sha256"]:
            raise ValueError("local_mobar_preset_changed_review_required")
        if entry["id"] == "elastic":
            code += """
var report = $.global.MOBAR_ELASTIC_LAST_RESULT;
report.ok = report.applied > 0 && !report.errors.length;
if (!report.ok) report.error = report.errors.concat(report.skipped).join("; ") || "no_eligible_properties";
return report;"""
        return code
    if "legacy" in entry:
        root = (
            catalog.REPO_SCRIPT_ROOT
            if (catalog.REPO_SCRIPT_ROOT / (entry["legacy"] + ".jsx")).is_file()
            else catalog.INSTALLED_SCRIPT_ROOT
        )
        return catalog.read_script({"file": entry["legacy"] + ".jsx"}, root)
    return (ROOT / entry["source"]).read_text("utf-8")


def context() -> dict:
    require_enabled()
    code = (ROOT / "dispatch.jsx").read_text("utf-8")
    with bridge() as ae:
        return json.loads(
            ae.run_jsx(code.replace("/*CONFIG*/null", '{"contextOnly":true}'))
        )


def execute(
    command: str,
    mode: str | None = None,
    *,
    dry_run: bool = False,
    confirm: bool = False,
    expected_guard: str | None = None,
    expected_comp_id: int | None = None,
    expected_layer_ids: list[int] | None = None,
    whole_comp: bool = False,
    **options: Any,
) -> dict:
    entry = next((e for e in manifest()["commands"] if e["id"] == command), None)
    if entry is None:
        raise ValueError("Unknown command ID. Use ae_mobar_help to search.")
    mode = entry["modes"][0] if mode is None else mode
    if mode not in entry["modes"]:
        raise ValueError(f"Unsupported mode. Choices: {entry['modes']}")
    if any(type(x) is not bool for x in (dry_run, confirm, whole_comp)):
        raise ValueError("Boolean flags must be true or false")

    def valid_id(v):
        return type(v) is int and 0 < v <= 0xFFFFFFFF

    if expected_guard is not None and (not isinstance(expected_guard, str) or not expected_guard):
        raise ValueError("invalid expected_guard")
    if expected_comp_id is not None and not valid_id(expected_comp_id):
        raise ValueError("invalid expected_comp_id")
    if expected_layer_ids is not None and (
        not isinstance(expected_layer_ids, list)
        or not all(valid_id(i) for i in expected_layer_ids)
        or len(set(expected_layer_ids)) != len(expected_layer_ids)
    ):
        raise ValueError("invalid expected_layer_ids")
    param = PARAMETERS.get(command)
    if set(options) - ({param[0]} if param else set()) or (
        whole_comp and entry["scope"] != "wide"
    ):
        raise ValueError("Unsupported argument for " + command)
    if param:
        key = param[0]
        v = options.setdefault(key, 1 if key == "count" else None)
        if key == "value":
            valid = type(v) in (int, float) and math.isfinite(v)
        elif key == "target_comp_id":
            valid = valid_id(v)
        else:
            valid = type(v) is int and (
                v >= 1 if key == "count" else abs(v) <= 0x7FFFFFFF
            )
        if not valid:
            raise ValueError("Invalid or missing parameter: " + key)
    require_enabled()
    if not dry_run:
        authorize(entry["risk"], confirm=confirm)
    cfg = dict(
        id=command,
        mode=mode,
        scope=entry["scope"],
        risk=entry["risk"],
        dryRun=dry_run,
        expectedGuard=expected_guard,
        compId=expected_comp_id,
        layerIds=expected_layer_ids,
        whole=whole_comp,
        action=entry.get("action"),
        **options,
    )
    if command == "cosine-sway":
        body = (ROOT / "cosine-sway.jsx").read_text("utf-8")
        if mode != "native":
            try:
                original = _source(entry)
            except (OSError, KeyError, TypeError, ValueError):
                if mode == "original":
                    raise
            else:
                cfg["hasOriginal"] = True
                body = ('if (cfg.useOriginal) {\n' + original +
                        '\nreturn {backend:"panel_preset"};\n}\n' + body)
    else:
        body = _source(entry)
    code = _dispatch_code(cfg, body)
    result = _run(code)
    if command == "export-png" and result.get("ok") and not dry_run:
        from .previews import _wait_for_complete_file

        try:
            result["detail"]["bytes"] = _wait_for_complete_file(
                Path(result["detail"]["path"])
            )
        except (OSError, TimeoutError) as exc:
            result.update(ok=False, outcome="inspect", error=str(exc))
    return result


def _dispatch_code(config: dict, body: str) -> str:
    template = (ROOT / "dispatch.jsx").read_text("utf-8")
    header, payload = template.split("/*PAYLOAD*/")
    return (
        header.replace("/*CONFIG*/null", json.dumps(config, allow_nan=False))
        + body
        + payload
    )


def _run(code: str) -> dict:
    with bridge() as ae:
        return json.loads(ae.run_jsx(code, timeout=120000))


def select(
    comp_id: int,
    layer_ids: list[int],
    properties: list[dict] | None = None,
    dry_run: bool = False,
    confirm: bool = False,
) -> dict:
    """Select exact live targets by ID and property path without rewriting JSX."""

    def valid_id(value):
        return type(value) is int and 0 < value <= 0xFFFFFFFF

    if (
        not valid_id(comp_id)
        or not isinstance(layer_ids, list)
        or not all(map(valid_id, layer_ids))
    ):
        raise ValueError("invalid_layer_or_comp_id")
    if len(set(layer_ids)) != len(layer_ids):
        raise ValueError("duplicate_layer_id")
    if type(dry_run) is not bool or type(confirm) is not bool:
        raise ValueError("invalid_boolean")
    if properties is None:
        properties = []
    if not isinstance(properties, list):
        raise ValueError("invalid_properties")
    normalized = []
    seen = set()
    for item in properties:
        if not isinstance(item, dict) or set(item) - {"layer_id", "path", "keys"}:
            raise ValueError("invalid_property_spec")
        path, keys = item.get("path"), item.get("keys")
        layer = item.get("layer_id")
        if (
            not valid_id(layer)
            or layer not in layer_ids
            or not isinstance(path, list)
            or not path
        ):
            raise ValueError("invalid_property_target")
        if not all(valid_id(v) or (isinstance(v, str) and v) for v in path):
            raise ValueError("invalid_property_path")
        if keys is not None and (
            not isinstance(keys, list)
            or not all(map(valid_id, keys))
            or len(set(keys)) != len(keys)
        ):
            raise ValueError("invalid_key_indices")
        identity = (layer, tuple(path))
        if identity in seen:
            raise ValueError("duplicate_property_target")
        seen.add(identity)
        normalized.append({"layer_id": layer, "path": path, "keys": keys})
    require_enabled()
    if not dry_run:
        authorize("write", confirm=confirm)
    config = dict(
        id="select",
        scope="comp",
        risk="read" if dry_run else "write",
        compId=comp_id,
        layerIds=None,
        layer_ids=layer_ids,
        properties=normalized,
        planSelection=dry_run,
    )
    return _run(_dispatch_code(config, (ROOT / "selection.jsx").read_text("utf-8")))
