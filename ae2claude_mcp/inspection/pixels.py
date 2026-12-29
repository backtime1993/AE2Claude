"""Lossless SDK pixel probes, effect-stage comparisons and optional OCIO analysis."""

from __future__ import annotations

import base64
import hashlib
import uuid
import zlib
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, model_validator

from ..previews import preview_root, prune_if_due
from .host import (
    COMP,
    AtFrame,
    Id,
    Region,
    Request,
    check_region,
    jsx,
    native,
    state,
    verify,
)

_DEFAULT_CONFIG = "cg-config-v2.2.0_aces-v1.3_ocio-v2.4"
Space = Annotated[str, Field(min_length=1, max_length=160)]


class ColorTransform(Request):
    source: Space
    destination: Space
    config: Space = _DEFAULT_CONFIG


class ColorSpaces(Request):
    config: Space = _DEFAULT_CONFIG


class Pixels(AtFrame):
    layer_id: Id | None = None
    effect_index: Annotated[int, Field(ge=0, le=4095)] | None = None
    stage: Literal["output", "before", "after", "compare"] = "output"
    depth: Literal[8, 16, 32] = 32
    roi: Region | None = None
    downsample: Annotated[int, Field(ge=1, le=16)] = 1
    transform: ColorTransform | None = None
    save_samples: bool = False
    threshold: Annotated[float, Field(ge=0, le=100)] = 0.0001

    @model_validator(mode="after")
    def validate_target(self):
        check_region(self.roi)
        if self.roi and self.downsample != 1:
            raise ValueError("use full resolution for a pixel region")
        if self.stage == "output" and self.effect_index is not None:
            raise ValueError("select before, after or compare for an effect")
        if self.stage != "output" and (not self.layer_id or self.effect_index is None):
            raise ValueError("effect stages require layer_id and zero-based effect_index")
        return self


def config_for(name):
    import PyOpenColorIO as ocio

    configs = [row[0] for row in ocio.BuiltinConfigRegistry().getBuiltinConfigs()]
    if name not in configs:
        raise ValueError("use a bundled OCIO configuration from color_spaces")
    return ocio.Config.CreateFromBuiltinConfig(name), configs


def color_spaces(q: ColorSpaces):
    import PyOpenColorIO as ocio

    config, configs = config_for(q.config)
    return {
        "ok": True,
        "engine": "OpenColorIO " + ocio.__version__,
        "config": q.config,
        "configs": configs,
        "spaces": list(config.getColorSpaceNames()),
    }


def convert(rgba, options):
    """The caller names both spaces; never guess a transform from an ICC display name."""
    config, _ = config_for(options.config)
    if not config.getColorSpace(options.source) or not config.getColorSpace(options.destination):
        raise ValueError("unknown OCIO color space")
    cpu = config.getProcessor(options.source, options.destination).getDefaultCPUProcessor()
    result = np.ascontiguousarray(rgba, dtype=np.float32).copy()
    rgb = np.ascontiguousarray(result[..., :3])
    cpu.applyRGB(rgb)
    result[..., :3] = rgb
    return result


def unpack(encoded, expected):
    if type(expected) is not int or not 0 <= expected <= 32 * 1024 * 1024:
        raise ValueError("native payload exceeds budget")
    if not isinstance(encoded, str) or len(encoded) > (expected + 65536) * 2:
        raise ValueError("invalid native data")
    stream = zlib.decompressobj()
    data = stream.decompress(base64.b64decode(encoded, validate=True), expected + 1)
    if len(data) != expected or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError("invalid or incomplete native payload")
    return data


def fetch(
    ae, comp_id, time, *, layer_id=0, effect_index=-1, stage="output", depth=32, roi=None, downsample=1
):
    payload = native(
        ae,
        "pixel_probe",
        comp_id=comp_id,
        time=time,
        layer_id=layer_id,
        effect_index=effect_index,
        stage=stage,
        depth=depth,
        roi=roi or [],
        downsample=downsample,
    )
    width, height = payload["width"], payload["height"]
    dtype, white, fmt = {
        8: ("u1", 255, "rgba-u8"),
        16: ("<u2", 32768, "rgba-u16le"),
        32: ("<f4", 1, "rgba-f32le"),
    }[depth]
    if (
        type(width) is not int
        or type(height) is not int
        or min(width, height) < 1
        or payload.get("encoding") != fmt
        or payload.get("white") != white
        or payload.get("depth") != depth
        or roi
        and [width, height] != [roi[2] - roi[0], roi[3] - roi[1]]
    ):
        raise ValueError("unexpected native pixel layout")
    size = width * height * 4 * (depth // 8)
    raw = payload.pop("rgba") if "rgba" in payload else unpack(payload.pop("rgbaZlib"), size)
    if len(raw) != size:
        raise ValueError("incomplete native pixel probe")
    arr = np.frombuffer(raw, dtype=dtype).reshape(height, width, 4)
    arr = arr.astype(np.float32, copy=False) / np.float32(white)
    return arr, payload


def edge_evidence(rgba, finite=None, point=None):
    """Screen for neutral, partially transparent pixels beside a contrasting opaque interior.

    Coordinates are relative to this sample, after any requested downsampling.
    A deliberate outline can meet exactly the same test as a contaminated edge.
    """
    alpha = rgba[..., 3]
    if finite is None:
        finite = np.isfinite(rgba).all(axis=2)
    edge = (alpha > 0.01) & (alpha < 0.98) & finite
    interior = (alpha >= 0.98) & finite
    if not edge.any() or not interior.any():
        return {"white": 0, "black": 0, "examplesXY": {}, "atPoint": None}
    import cv2

    r, g, b = (rgba[..., i] for i in range(3))
    high = np.maximum(np.maximum(r, g), b)
    low = np.minimum(np.minimum(r, g), b)
    with np.errstate(invalid="ignore", over="ignore"):
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        edge &= (high - low) <= 0.1
    result = {"examplesXY": {}, "atPoint": None}
    for name, candidate, neighbor in (
        ("white", low >= 0.85, y <= 0.65),
        ("black", high <= 0.08, y >= 0.28),
    ):
        nearby = cv2.dilate((interior & neighbor).astype(np.uint8), None)
        hit = edge & candidate & (nearby > 0)
        result[name] = int(hit.sum())
        if result[name]:
            result["examplesXY"][name] = [
                [int(i % hit.shape[1]), int(i // hit.shape[1])] for i in np.flatnonzero(hit)[:4]
            ]
            if point is not None and hit[point[1], point[0]]:
                result["atPoint"] = name
    return result


def stats(rgba):
    finite = np.isfinite(rgba).all(axis=2)
    edges = edge_evidence(rgba, finite)
    valid = rgba[finite]
    visible = valid[valid[:, 3] > 1e-6]
    result = {
        "pixels": int(finite.size),
        "edgeCandidates": edges,
        "nonFinite": int(finite.size - len(valid)),
        "visible": len(visible),
        "negativeRGB": int((visible[:, :3] < 0).any(axis=1).sum()),
        "aboveWhiteRGB": int((visible[:, :3] > 1).any(axis=1).sum()),
        "fractionalAlpha": int(((valid[:, 3] > 0) & (valid[:, 3] < 1)).sum()),
        "alphaOutsideUnit": int(((valid[:, 3] < 0) | (valid[:, 3] > 1)).sum()),
        "nonzeroRGBAtZeroAlpha": int(((valid[:, 3] == 0) & (valid[:, :3] != 0).any(axis=1)).sum()),
    }
    if len(valid):
        result.update(
            minRGBA=valid.min(axis=0).tolist(),
            maxRGBA=valid.max(axis=0).tolist(),
            meanRGBA=valid.mean(axis=0, dtype=np.float64).tolist(),
        )
    if finite.size <= 64:
        result["samplesRGBA"] = [
            [float(x) if np.isfinite(x) else None for x in pixel] for pixel in rgba.reshape(-1, 4)
        ]
    return result


def visible_delta(a, b):
    """Largest per-channel change over black and white for straight, unbounded RGB.

    Normal over is affine in the backing color. For any backing RGB in [0,1],
    an absolute channel difference is largest at one of those two endpoints.
    Opacity is bounded for display only. This does not model layer blend modes.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    aa, ab = np.clip(a[..., 3:], 0, 1), np.clip(b[..., 3:], 0, 1)
    black = a[..., :3] * aa - b[..., :3] * ab
    white = black + (ab - aa)
    return np.maximum(np.abs(black), np.abs(white)).max(axis=-1)


def _difference_bounds(mask):
    # Reducing first avoids allocating two full arrays of indices for large solid layers.
    xs = np.flatnonzero(mask.any(axis=0))
    if not xs.size:
        return None
    ys = np.flatnonzero(mask.any(axis=1))
    return [int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1]


def compare(a, b, threshold):
    """Keep raw sample statistics separate from the visible difference heat map."""
    if a.shape != b.shape:
        return {"comparable": False, "reason": "different_stage_bounds"}, None
    value = np.empty(a.shape[:2], np.float64)
    visible = np.empty_like(value)
    bad = 0
    total = 0.0
    step = max(1, 65536 // a.shape[1])
    for start in range(0, len(a), step):
        ix = slice(start, start + step)
        with np.errstate(invalid="ignore"):
            d = np.abs(a[ix].astype(np.float64) - b[ix])
            heat = visible_delta(a[ix], b[ix])
        invalid = ~np.isfinite(d).all(axis=2)
        d[invalid] = 0
        heat[invalid] = 0
        bad += int(invalid.sum())
        total += float(d.sum())
        value[ix] = d.max(axis=2)
        visible[ix] = heat
    valid = value.size - bad
    mask = value > threshold
    seen = visible > threshold
    hidden = mask & (a[..., 3] <= 0) & (b[..., 3] <= 0)
    return {
        "comparable": True,
        "threshold": threshold,
        "changedPixels": int(mask.sum()),
        "nonFinite": bad,
        "maxAbs": float(value.max()),
        "meanAbs": total / (4 * valid) if valid else None,
        "bboxInRegion": _difference_bounds(mask),
        "fullyTransparentChanges": int(hidden.sum()),
        "visible": {
            "method": "normal-over-black-and-white",
            "changedPixels": int(seen.sum()),
            "bboxInRegion": _difference_bounds(seen),
            "maxAbs": float(visible.max()),
        },
    }, visible


def preview(rgba, prefix="frame"):
    """Only the display copy is clamped. All statistics operate on the original float values."""
    from PIL import Image

    uid = uuid.uuid4().hex
    path = preview_root() / (prefix + "-" + uid + ".png")
    image = Image.fromarray(np.rint(np.clip(np.nan_to_num(rgba), 0, 1) * 255).astype(np.uint8))
    image.save(path, format="PNG", compress_level=2)
    return str(path)


def _save(arr):
    path = preview_root() / ("probe55-" + uuid.uuid4().hex + ".npy")
    with path.open("xb") as f:
        np.save(f, arr, allow_pickle=False)
    return {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "format": "float32, H x W x RGBA, nominal white 1, before OCIO",
    }


def pixels(ae, q: Pixels):
    before = state(ae, q.comp_id, q.frame)
    if not q.layer_id:
        check_region(q.roi, before["width"], before["height"])
    color = jsx(
        ae,
        COMP
        + """
    return JSON.stringify({ok:true,bitsPerChannel:p.bitsPerChannel,workingSpace:p.workingSpace,
                           linearize:!!p.linearizeWorkingSpace,linearBlending:p.linearBlending});""",
        comp=q.comp_id,
    )
    if q.transform:
        convert(np.zeros((1, 1, 4), dtype=np.float32), q.transform)
    prune_if_due()
    stage_names = ["before", "after"] if q.stage == "compare" else [q.stage]
    outputs, arrays, display, previews = [], [], [], []
    for stage in stage_names:
        arr, meta = fetch(
            ae,
            q.comp_id,
            q.frame * before["step"],
            layer_id=q.layer_id or 0,
            stage=stage,
            depth=q.depth,
            roi=q.roi,
            downsample=q.downsample,
            effect_index=q.effect_index if q.effect_index is not None else -1,
        )
        row = {
            "stage": stage,
            "effectMatchName": meta["effectMatchName"],
            "width": meta["width"],
            "height": meta["height"],
            "stats": stats(arr),
        }
        if q.save_samples:
            row["samples"] = _save(arr)
        arrays.append(arr)
        if q.transform:
            arr = convert(arr, q.transform)
            row["convertedStats"] = stats(arr)
            display.append(arr)
        row["preview"] = preview(arr)
        previews.append(row["preview"])
        outputs.append(row)
    verify(ae, before)
    result = {
        "ok": True,
        "compId": q.comp_id,
        "layerId": q.layer_id,
        "effectIndex": q.effect_index,
        "frame": q.frame,
        "depth": q.depth,
        "projectColor": color,
        "roi": q.roi,
        "downsample": q.downsample,
        "space": "layer" if q.layer_id else "composition",
        "stages": outputs,
        "previews": previews,
        "transform": q.transform.model_dump() if q.transform else None,
        "scope": "Straight RGBA request. Preview is clipped to 8-bit. Requested depth cannot recover earlier clipping.",
    }
    if len(arrays) == 2:
        if outputs[0]["effectMatchName"] != outputs[1]["effectMatchName"]:
            raise RuntimeError("effect_changed_during_probe")
        diff, delta = compare(*arrays, q.threshold)
        result["difference"] = diff
        if q.transform:
            converted, delta = compare(*display, q.threshold)
            result["convertedDifference"] = converted
        result["differencePreviewSpace"] = q.transform.destination if q.transform else "native"
        if delta is not None:
            result["differencePreviewMetric"] = "normal-over-black-and-white"
            heat = np.zeros((*delta.shape, 3), dtype=np.float32)
            heat[..., 0] = np.minimum(1, delta)
            heat[..., 1] = np.minimum(1, delta * 0.28)
            previews.append(preview(heat, "diff"))
    return result
