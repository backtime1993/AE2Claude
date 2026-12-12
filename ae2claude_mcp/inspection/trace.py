"""Follow a sampled screen point through planar layer instances and effect boundaries."""

from __future__ import annotations

import math
from typing import Annotated

import numpy as np
from pydantic import Field

from .geometry import matrices, transform
from .host import AtFrame, Frame, state, verify
from .pixels import edge_evidence, fetch, preview, stats, visible_delta
from .scene import scene


class Trace(AtFrame):
    x: Frame
    y: Frame
    max_layers: Annotated[int, Field(ge=1, le=48)] = 12
    max_depth: Annotated[int, Field(ge=1, le=10)] = 5
    max_effects: Annotated[int, Field(ge=0, le=48)] = 12
    radius: Annotated[int, Field(ge=0, le=128)] = 12


def _point(ae, comp, t, x, y, width, height, **kwargs):
    roi = [max(x - 1, 0), max(y - 1, 0), min(x + 2, width), min(y + 2, height)]
    try:
        data, meta = fetch(ae, comp, t, roi=roi, depth=32, **kwargs)
    except (RuntimeError, ValueError) as exc:
        # An effect may shrink the bounds. Only retry an explicit region rejection.
        if "roi_outside_world" not in str(exc) or roi == [x, y, x + 1, y + 1]:
            raise
        roi = [x, y, x + 1, y + 1]
        data, meta = fetch(ae, comp, t, roi=roi, depth=32, **kwargs)
    local = [x - roi[0], y - roi[1]]
    pixel = data[local[1], local[0]]
    if not np.isfinite(pixel).all():
        raise ValueError("nonfinite_pixel_at_trace_point")
    meta["edgeHint"] = edge_evidence(data, point=local)["atPoint"]
    return pixel, meta


def _unsupported(exc):
    # A blocked or timed-out host must never be probed repeatedly.
    return any(
        tag in str(exc)
        for tag in (
            "roi_outside_world",
            "unexpected_roi_world",
            "non_image_layer",
            "nonfinite_pixel",
            "missing_effect",
            "unexpected_world_type_or_size",
        )
    )


def trace(ae, q: Trace):
    before = state(ae, q.comp_id, q.frame)
    if q.x >= before["width"] or q.y >= before["height"]:
        raise ValueError("point outside composition")
    t = q.frame * before["step"]
    area = [
        max(0, q.x - q.radius),
        max(0, q.y - q.radius),
        min(before["width"], q.x + q.radius + 1),
        min(before["height"], q.y + q.radius + 1),
    ]
    patch, _ = fetch(ae, q.comp_id, t, roi=area)
    final = patch[q.y - area[1], q.x - area[0]]
    if not np.isfinite(final).all():
        raise ValueError("nonfinite pixel in composition")
    remaining = {"layers": q.max_layers, "effects": q.max_effects}
    limits = set()
    hits = []

    def walk(cid, time, pos, path, seen):
        if cid in seen or len(path) >= q.max_depth:
            limits.add("depth_or_cycle")
            return
        if remaining["layers"] <= 0:
            limits.add("layer_budget")
            return
        info = scene(ae, cid, time, limit=remaining["layers"])
        if info["truncated"]:
            limits.add("layer_budget")
        mats, warnings = matrices(ae, info)
        limits.update(warnings)
        transmission = 1.0
        for item in info["layers"]:
            if not item["visibleCandidate"]:
                continue
            lid = item["layerId"]
            try:
                plane = mats[lid]
                local = transform(np.linalg.inv(plane), [pos])[0]
            except np.linalg.LinAlgError:
                limits.add("singular_layer")
                continue
            if not local:
                continue
            x, y = map(math.floor, local)
            if not (0 <= x < item["width"] and 0 <= y < item["height"]):
                if item["effects"] or item["isText"] or item["isShape"]:
                    limits.add("outside_nominal_layer_world")
                continue
            if remaining["layers"] <= 0:
                limits.add("layer_budget")
                return
            remaining["layers"] -= 1
            full_path = [*path, lid]
            row = {
                "layerPath": full_path,
                "compId": cid,
                "layerId": lid,
                "name": item["name"],
                "compTime": time,
                "layerPoint": local,
                "sourceId": item["sourceId"],
                "sourceTime": item["sourceTime"],
                "sourceFrame": item["sourceFrame"],
                "opacity": item["opacity"],
                "effects": [],
            }
            flags = [
                name
                for name in ("adjustment", "matte", "collapse", "threeD", "motionBlur", "frameBlending")
                if item.get(name)
            ]
            if not item["normal"]:
                flags.append("non_normal_blend")
            if item["isText"] or item["isShape"]:
                flags.append("generated_content")
            row["limitations"] = flags
            if flags:
                transmission = None
            try:
                sample = (ae, cid, time, x, y, item["width"], item["height"])
                pixel, pm = _point(*sample, layer_id=lid)
                row["layerRGBA"] = pixel.tolist()
                row["edgeHint"] = pm["edgeHint"]
                row["alphaAtPoint"] = float(pixel[3])
                if transmission is not None:
                    alpha = float(np.clip(pixel[3], 0, 1)) * item["opacity"] / 100
                    row["estimatedWeightInParent"] = transmission * alpha
                    transmission *= 1 - alpha
                if not path:
                    row["maxScreenDifference"] = float(np.max(np.abs(final.astype(float) - pixel)))
                if item["effectsTruncated"]:
                    limits.add("effect_metadata_budget")
                for effect in item["effects"]:
                    if not effect.get("enabled") or not item["effectsActive"]:
                        continue
                    if remaining["effects"] <= 0:
                        limits.add("effect_budget")
                        break
                    remaining["effects"] -= 1
                    params = {"layer_id": lid, "effect_index": effect["index"]}
                    a, am = _point(*sample, stage="before", **params)
                    b, bm = _point(*sample, stage="after", **params)
                    if (
                        am["effectMatchName"] != bm["effectMatchName"]
                        or am["effectMatchName"] != effect["matchName"]
                    ):
                        raise RuntimeError("effect_order_changed")
                    row["effects"].append(
                        {
                            **effect,
                            "beforeRGBA": a.tolist(),
                            "afterRGBA": b.tolist(),
                            "edgeBefore": am["edgeHint"],
                            "edgeAfter": bm["edgeHint"],
                            "maxDelta": float(np.max(np.abs(a.astype(float) - b))),
                            "visibleMaxDelta": float(visible_delta(a, b)),
                        }
                    )
            except (RuntimeError, ValueError) as exc:
                if not _unsupported(exc):
                    raise
                row["limitations"].append("layer_or_effect_pixel_unavailable")
                transmission = None
            hits.append(row)
            if item["sourceKind"] == "comp" and item["sourceInRange"]:
                if item["collapse"]:
                    limits.add("collapsed_precomp")
                else:
                    if item["effects"]:
                        row["limitations"].append("nested_point_before_possible_distortion")
                    walk(item["sourceId"], item["sampleTime"], local, full_path, seen | {cid})

    walk(q.comp_id, t, [q.x + 0.5, q.y + 0.5], [], set())
    verify(ae, before)
    return {
        "ok": True,
        "compId": q.comp_id,
        "frame": q.frame,
        "point": [q.x, q.y],
        "rgba": final.tolist(),
        "region": area,
        "regionStats": stats(patch),
        "previews": [preview(patch)],
        "candidates": hits,
        "limitations": sorted(limits),
        "scope": "Top-to-bottom geometric candidates with independent layer and effect samples. "
        "A stage delta is measured at a layer pixel, not a causal attribution of the final composite. "
        "Weights apply to normal planar layers within a parent, not to mattes or 3D occlusion.",
    }
