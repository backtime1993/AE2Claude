"""Normalize native bulk writes against the target composition and verify actual keys."""
from __future__ import annotations

import math

from ae_native_protocol import normalize_request

EPSILON = 0.001


def _read(ae, request, fps, wanted):
    result = {}
    offset = 0
    while True:
        page = ae.get_native_keyframes(request["layer_id"], request["path"],
                                       request["comp_id"], offset, 4096)
        rows = page.get("keyframes")
        if not page.get("ok") or rows is None:
            raise RuntimeError(page.get("error", "key_read_unavailable"))
        for key in rows:
            position = key["time"] * fps
            frame = math.floor(position + .5)
            if frame in wanted and abs(position - frame) <= EPSILON:
                if frame in result:
                    raise RuntimeError("multiple_keys_on_frame")
                result[frame] = key["value"]
        offset += len(rows)
        if offset >= page.get("total", offset) or (rows and rows[-1]["time"] * fps > max(wanted)+1):
            return result
        if not rows or offset >= 65536:
            raise RuntimeError("key_read_truncated")


def _same(actual, expected):
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return False
        # The native 2D Position stream has a trailing Z component.
        if len(actual) == 3 and len(expected) == 2 and actual[2] == 0:
            actual = actual[:2]
        return len(actual) == len(expected) and all(_same(a, b) for a, b in zip(actual, expected))
    return isinstance(actual, (int, float)) and math.isclose(actual, expected, abs_tol=1e-5, rel_tol=1e-5)


def write_native(ae, request, policy):
    if policy not in ("snap", "strict"):
        raise ValueError("frame_policy must be snap or strict")
    request = normalize_request("set_keyframes", request)
    meta = ae.get_native_snapshot(request["comp_id"], 1, 1).get("composition")
    if not meta or not meta.get("frameRate"):
        raise RuntimeError("frame_grid_unavailable")
    request["comp_id"] = meta["id"]
    fps = meta["frameRate"]
    wanted, snapped = {}, []
    for key in request["keyframes"]:
        position = key["time"] * fps
        frame = math.floor(position + .5)
        if frame in wanted:
            raise ValueError("duplicate_frame_destination")
        if abs(position-frame) > EPSILON:
            if policy == "strict":
                raise ValueError("off_grid_key")
            snapped.append(frame)
        wanted[frame] = key["value"]
        key["time"] = frame / fps
    if snapped and _read(ae, request, fps, set(snapped)):
        raise ValueError("snap_destination_occupied")
    response = ae._native_request("set_keyframes", request)
    response["grid"] = {"fps": fps, "snappedFrames": snapped}
    if request["dry_run"] or not response.get("ok"):
        return response
    try:
        actual = _read(ae, request, fps, wanted)
        mismatch = [frame for frame, value in wanted.items() if not _same(actual.get(frame), value)]
        if mismatch:
            response["mismatchFrames"] = mismatch
            raise RuntimeError("key_readback_mismatch")
        response["verifiedKeys"] = len(wanted)
    except Exception as exc:
        response.update(ok=False, error=str(exc), outcome="applied_unverified", retrySafe=False)
    return response
