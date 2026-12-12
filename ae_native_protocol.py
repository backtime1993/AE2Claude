"""Shared, dependency-free validation for the structured C++ automation endpoint."""
from __future__ import annotations

import hashlib
import math
import struct
from typing import Any

REVISION = "native-automation-5.5"
OPERATIONS = {
    "pixel_probe": "native_pixel_probe",
    "audio_pcm": "native_audio_pcm",
    "render_changes": "native_render_changes",
    "set_stream_flag":"native_set_stream_flag",
    "audio_envelope":"native_audio_envelope",
    "text_outlines":"native_text_outlines",
    "render_frames": "native_render_frames",
    "get_keyframes_batch": "native_get_keyframes_batch",
    "property_batch": "native_agent_stream_batch",
    "inspect_streams": "native_agent_inspect_streams",
    "snapshot": "native_snapshot",
    "sample_property": "native_sample_property",
    "sample_properties": "native_sample_properties",
    "footage_inventory": "native_footage_inventory",
    "get_keyframes": "native_get_keyframes",
    "set_keyframes": "native_set_keyframes",
    "set_keyframe_ease": "native_set_keyframe_ease",
    "set_layer_controls": "native_set_layer_controls",
    "layer_transforms": "native_layer_transforms",
}

LAYER_FLAGS = frozenset({"enabled", "audio_active", "effects_active", "motion_blur", "shy", "solo", "guide", "adjustment"})
BLEND_MODES = frozenset({"normal", "add", "multiply", "screen", "overlay", "difference"})


def frame_digest(width: int, height: int, rgba: bytes) -> str:
    """Fingerprint exact RGBA bytes and their layout before transport compression."""
    if not 0 < width <= 1000000 or not 0 < height <= 1000000 or len(rgba) != width * height * 4:
        raise ValueError("invalid_frame_layout")
    digest = hashlib.sha256(struct.pack("<II", width, height))
    digest.update(rgba)
    return digest.hexdigest()


def operation_contracts(available=None) -> dict:
    """Static discovery without starting AE. Availability comes from live health."""
    limits = {
        "pixel_probe": {"bits": [8, 16, 32], "downsample": 16, "rawBytes": 33554432},
        "audio_pcm": {"seconds": 120, "sampleRate": 22050, "channels": 1},
        "render_changes": {"ranges": 512, "videoOnly": True},
        "get_keyframes_batch": {"targets":128,"total_keys":16384},
        "property_batch":{"operations":256}, "inspect_streams":{"nodes":4096},
        "set_stream_flag":{"path":64},
        "audio_envelope":{"seconds":120},"text_outlines":{"vertices":65536},
        "render_frames": {"times": 16, "downsample": 16, "rawBytes": 33554432, "known_hashes": 16},
        "snapshot": {"max_items": 2000, "max_layers": 2000},
        "sample_property": {"times": 2048},
        "sample_properties": {"properties": 64, "times": 2048, "total_samples": 4096},
        "footage_inventory": {"max_items": 2000},
        "get_keyframes": {"max_keys": 4096},
        "set_keyframes": {"keyframes": 4096},
        "set_keyframe_ease": {"keyframes": 4096},
        "set_layer_controls": {"changes": 256},
        "layer_transforms": {"layer_ids": 64, "times": 64, "total_matrices": 1024},
    }
    return {name: {"risk": "write" if name.startswith("set_") or name=="property_batch" else "read", "limits": limits[name],
                   "dispatches": 1, "dryRunDefault": True if name.startswith("set_") else None,
                   "undo": "single-group" if name.startswith("set_") else None}
            for name in OPERATIONS if available is None or name in available}


def _write_options(take, result, default):
    result["dry_run"] = _boolean(take("dry_run", True), "dry_run")
    name = take("undo_name", default)
    if not isinstance(name, str) or not 1 <= len(name.encode("utf-8")) <= 200 or "\0" in name:
        raise ValueError("undo_name must be 1..200 UTF-8 bytes without NUL")
    result["undo_name"] = name


def _integer(value: Any, name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    return value


def _boolean(value: Any, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be boolean")
    return value


def _number(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("values must be finite numbers, not booleans")
    return float(value)


def _time(value: Any) -> float:
    value = _number(value)
    if abs(value) > 86400:
        raise ValueError("time must be within +/-86400 seconds")
    return value


def quantized_time(seconds: float) -> float:
    """Match C++ llround and the signed 32-bit A_Time numerator."""
    scale = 1_000_000
    while abs(seconds) * scale > 2_147_483_646:
        scale //= 10
    return math.copysign(math.floor(abs(seconds) * scale + 0.5), seconds) / scale


def _list(value: Any, name: str, maximum: int) -> list:
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        raise ValueError(f"{name} must contain 1..{maximum} entries")
    return value


def _path(value: Any) -> list[str | int]:
    result = []
    for step in _list(value, "path", 64):
        if type(step) is int:
            result.append(_integer(step, "path index", 0, 2_147_483_647))
        elif isinstance(step, str) and 0 < len(step.encode("utf-8")) <= 255 and "\0" not in step:
            result.append(step)
        else:
            raise ValueError("path requires matchNames or zero-based integer indices")
    return result


def normalize_request(operation: str, arguments: dict) -> dict:
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise ValueError("unknown_native_operation")
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be an object")
    remaining = dict(arguments)
    def take(name: str, default: Any = None) -> Any:
        return remaining.pop(name, default)
    result = {} if operation == "footage_inventory" else {"comp_id": _integer(take("comp_id", 0), "comp_id", 0, 2_147_483_647)}
    if operation in {"pixel_probe", "audio_pcm", "render_changes"} and not result["comp_id"]:
        raise ValueError("inspection requires an explicit comp_id")
    if operation == "pixel_probe":
        roi = take("roi", [])
        if not isinstance(roi, list) or len(roi) not in (0, 4):
            raise ValueError("roi requires [left, top, right, bottom]")
        result.update(layer_id=_integer(take("layer_id", 0), "layer_id", 0, 2147483647),
                      time=_time(take("time", 0)), depth=_integer(take("depth", 32), "depth", 8, 32),
                      effect_index=_integer(take("effect_index", -1), "effect_index", -1, 4095),
                      stage=take("stage", "output"),
                      downsample=_integer(take("downsample", 1), "downsample", 1, 16),
                      roi=[_integer(v, "roi", 0, 30000) for v in roi])
        if result["depth"] not in (8, 16, 32) or result["time"] < 0:
            raise ValueError("expect a valid depth and nonnegative time")
        if result["effect_index"] < 0:
            if result["stage"] != "output":
                raise ValueError("before/after requires effect_index")
        elif not result["layer_id"] or result["stage"] not in ("before", "after"):
            raise ValueError("effect requires layer_id and before/after stage")
        if roi and (roi[0] >= roi[2] or roi[1] >= roi[3] or result["downsample"] != 1 or
                    (roi[2]-roi[0])*(roi[3]-roi[1])*result["depth"]//2 > 33554432):
            raise ValueError("invalid pixel region or exceeds 32 MiB")
    elif operation == "render_changes":
        token = take("since", "")
        if not isinstance(token, str) or token and (
                len(token) != 32 or any(c not in "0123456789abcdef" for c in token)):
            raise ValueError("since must be a returned video token")
        ranges = []
        for entry in _list(take("ranges"), "ranges", 512):
            if not isinstance(entry, list) or len(entry) != 2:
                raise ValueError("each range requires [start, duration] in seconds")
            start, length = map(_time, entry)
            if start < 0 or length < .000001:
                raise ValueError("invalid time interval")
            ranges.append([start, length])
        result.update(since=token, ranges=ranges)
    elif operation == "audio_pcm":
        result.update(start=_time(take("start", 0)), duration=_number(take("duration")))
        if result["start"] < 0 or not 0 < result["duration"] <= 120:
            raise ValueError("invalid audio interval")
    elif operation=="set_stream_flag":
        flag=take("flag")
        if flag not in ("active","hidden"):raise ValueError("flag must be active or hidden")
        result.update(layer_id=_integer(take("layer_id"),"layer_id",1,2147483647),path=_path(take("path")),flag=flag,
                      value=_boolean(take("value"),"value"),dry_run=_boolean(take("dry_run",True),"dry_run"))
    elif operation=="audio_envelope":
        result.update(start=_time(take("start",0)),duration=_number(take("duration")),window_ms=_integer(take("window_ms",40),"window_ms",10,500))
        if result["start"]<0 or not 0<result["duration"]<=120:raise ValueError("invalid audio interval")
    elif operation=="text_outlines":
        result.update(layer_id=_integer(take("layer_id"),"layer_id",1,2147483647),time=_time(take("time",0)))
    elif operation in {"property_batch","inspect_streams"}:
        selector=take("layer")
        if not isinstance(selector,dict) or len(selector)!=1 or not set(selector)<={"id","index","name"}:
            raise ValueError("one layer selector required")
        key,value=next(iter(selector.items()))
        if key=="name":
            if not isinstance(value,str) or not value: raise ValueError("invalid layer name")
        else: _integer(value,key,1,2147483647)
        comp=result.pop("comp_id")
        result["layer"]={key:value}
        if operation=="property_batch":
            ops=_list(take("operations"),"operations",256)
            for row in ops:
                if not isinstance(row,dict) or row.get("action") not in {"get","set"}:raise ValueError("invalid operation")
                _path(row.get("path"))
                if row.get("time") is not None:_time(row["time"])
                if row["action"]=="set":
                    v=row.get("value")
                    for x in (v if isinstance(v,list) else [v]):_number(x)
            result["operations"]=ops
            _write_options(take,result,"AE2Claude Property Batch")
            result["fail_fast"]=_boolean(take("fail_fast",True),"fail_fast")
        else:
            path=take("path",[])
            result.update(path=_path(path) if path else [],max_depth=_integer(take("max_depth",3),"max_depth",1,16),max_nodes=_integer(take("max_nodes",512),"max_nodes",1,4096))
        result["comp_id"]=comp
    elif operation=="get_keyframes_batch":
        targets=_list(take("targets"),"targets",128)
        result["targets"]=[{"layer_id":_integer(p["layer_id"],"layer_id",1,2147483647),"path":_path(p["path"])} for p in targets]
        result["max_keys"]=_integer(take("max_keys",1000),"max_keys",1,4096)
    elif operation == "render_frames":
        samples = take("times", [])
        roi = take("roi", [])
        if not isinstance(samples, list) or len(samples) > 16:
            raise ValueError("times must contain at most 16 seconds")
        if "known_hashes" in remaining:
            hashes = _list(take("known_hashes"), "known_hashes", 16)
            if len(hashes) != len(samples) or any(
                not isinstance(value, str) or len(value) != 64 or
                any(c not in "0123456789abcdef" for c in value) for value in hashes
            ):
                raise ValueError("known_hashes requires one lowercase SHA-256 per sample time")
            result["known_hashes"] = list(hashes)
        if not isinstance(roi, list) or len(roi) not in (0, 4):
            raise ValueError("roi requires [left,top,right,bottom]")
        result.update(times=[_time(t) for t in samples],display=_boolean(take("display",False),"display"),
                      downsample=_integer(take("downsample", 1), "downsample", 1, 16),
                      layer_id=_integer(take("layer_id", 0), "layer_id", 0, 2147483647),
                      roi=[_integer(v,"roi",0,30000) for v in roi])
        if any(t < 0 for t in result["times"]) or roi and (roi[0]>=roi[2] or roi[1]>=roi[3] or result["layer_id"] or result["downsample"]!=1):
            raise ValueError("invalid render time or region")
    elif operation == "footage_inventory":
        result.update(offset=_integer(take("offset", 0), "offset", 0, 100000),
                      max_items=_integer(take("max_items", 500), "max_items", 1, 2000),
                      include_proxy=_boolean(take("include_proxy", True), "include_proxy"))
    elif operation == "sample_properties":
        properties = []
        for prop in _list(take("properties"), "properties", 64):
            if not isinstance(prop, dict) or set(prop) != {"layer_id", "path"}:
                raise ValueError('each property requires exactly layer_id and path')
            properties.append({"layer_id": _integer(prop['layer_id'], 'layer_id', 1, 2_147_483_647),
                               "path": _path(prop['path'])})
        result['times'] = [_time(t) for t in _list(take('times'), 'times', 2048)]
        if len(properties) * len(result['times']) > 4096:
            raise ValueError('at most 4096 property/time samples per call')
        result['properties'] = properties
        result['pre_expression'] = _boolean(take('pre_expression', False), 'pre_expression')
    elif operation == "set_layer_controls":
        changes, seen = [], set()
        for change in _list(take("changes"), "changes", 256):
            if not isinstance(change, dict) or set(change) - {"layer_id", "flags", "blend_mode"}:
                raise ValueError("layer change requires layer_id and flags and/or blend_mode")
            layer = _integer(change.get("layer_id"), "layer_id", 1, 2_147_483_647)
            if layer in seen:
                raise ValueError("duplicate layer_id")
            seen.add(layer)
            flags = change.get("flags", {})
            if not isinstance(flags, dict) or set(flags) - LAYER_FLAGS:
                raise ValueError("unsupported layer flags")
            row = {"layer_id": layer, "flags": {k: _boolean(v, k) for k, v in flags.items()}}
            if "blend_mode" in change:
                mode = change["blend_mode"]
                if not isinstance(mode, str) or mode not in BLEND_MODES:
                    raise ValueError("unsupported blend_mode")
                row["blend_mode"] = mode
            if not flags and "blend_mode" not in row:
                raise ValueError("empty layer change")
            changes.append(row)
        result["changes"] = changes
        _write_options(take, result, "AE2Claude Native Layer Controls")
    elif operation == "snapshot":
        result.update(max_items=_integer(take("max_items", 500), "max_items", 1, 2000),
                      max_layers=_integer(take("max_layers", 500), "max_layers", 1, 2000))
    elif operation == "layer_transforms":
        result["layer_ids"] = [_integer(v, "layer_id", 1, 2_147_483_647)
                               for v in _list(take("layer_ids"), "layer_ids", 64)]
        result["times"] = [_time(t) for t in _list(take("times"), "times", 64)]
        if len(result["layer_ids"]) * len(result["times"]) > 1024:
            raise ValueError("at most 1024 matrices per call")
    else:
        result["layer_id"] = _integer(take("layer_id"), "layer_id", 1, 2_147_483_647)
        result["path"] = _path(take("path"))
        if operation == "sample_property":
            result["times"] = [_time(t) for t in _list(take("times"), "times", 2048)]
            result["pre_expression"] = _boolean(take("pre_expression", False), "pre_expression")
        elif operation == "get_keyframes":
            result["start_index"] = _integer(take("start_index", 0), "start_index", 0, 1_000_000)
            result["max_keys"] = _integer(take("max_keys", 1000), "max_keys", 1, 4096)
        elif operation == "set_keyframe_ease":
            frames, seen = [], set()
            for frame in _list(take("keyframes"), "keyframes", 4096):
                if not isinstance(frame, dict) or set(frame) != {"index", "temporal_ease"}:
                    raise ValueError("ease key requires exactly index and temporal_ease")
                index = _integer(frame["index"], "index", 0, 1_000_000)
                if index in seen:
                    raise ValueError("duplicate key index")
                seen.add(index)
                ease = []
                for dimension in _list(frame["temporal_ease"], "temporal_ease", 4):
                    if not isinstance(dimension, list) or len(dimension) != 4:
                        raise ValueError("ease dimension requires [inSpeed,inInfluence,outSpeed,outInfluence]")
                    values = [_number(v) for v in dimension]
                    if not all(0.001 <= values[i] <= 1 for i in (1, 3)):
                        raise ValueError("native influence is a fraction in 0.001..1")
                    ease.append(values)
                frames.append({"index": index, "temporal_ease": ease})
            result["keyframes"] = frames
            _write_options(take, result, "AE2Claude Native Keyframe Ease")
        else:
            frames = []
            previous = -math.inf
            for frame in _list(take("keyframes"), "keyframes", 4096):
                if not isinstance(frame, dict) or set(frame) != {"time", "value"}:
                    raise ValueError("each keyframe requires exactly time and value")
                t = _time(frame["time"])
                actual = quantized_time(t)
                if actual <= previous:
                    raise ValueError("keyframe times must increase after native time quantization")
                previous = actual
                value = frame["value"]
                if isinstance(value, list):
                    if not 2 <= len(value) <= 4:
                        raise ValueError("vector requires 2..4 values; colors use RGBA")
                    value = [_number(v) for v in value]
                else:
                    value = _number(value)
                frames.append({"time": t, "value": value})
            result["keyframes"] = frames
            result["dry_run"] = _boolean(take("dry_run", True), "dry_run")
            undo_name = take("undo_name", "AE2Claude Native Keyframes")
            if not isinstance(undo_name, str) or not 1 <= len(undo_name.encode("utf-8")) <= 200 or "\0" in undo_name:
                raise ValueError("undo_name must be 1..200 UTF-8 bytes without NUL")
            result["undo_name"] = undo_name
    if remaining:
        raise ValueError("unknown native arguments: " + ", ".join(sorted(remaining)))
    return result
