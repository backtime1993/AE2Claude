"""Bounded contact sheets and pixel comparisons built on the existing preview path.

Capture references are persistent, hash-checked manifests; no arbitrary path reads.
Metrics describe decoded preview pixels, not HDR/source scene values.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageStat

from .previews import _rust_encoder, batch_preview, preview_root, render_preview, save_preview_png
from .runtime import require_enabled


def _digest(path: Path) -> str:
    encoder=_rust_encoder()
    if encoder is not None and hasattr(encoder,"digest_file"):
        return encoder.digest_file(path)
    with path.open("rb") as file:
        return hashlib.file_digest(file,"sha256").hexdigest()


def _artifact(image: Image.Image, prefix: str) -> dict[str, Any]:
    path = preview_root() / f"{prefix}-{uuid.uuid4().hex}.png"
    encoder = save_preview_png(image, path)
    return {"path": str(path), "pngEncoder": encoder, "width": image.width, "height": image.height,
            "sha256": _digest(path), "sizeBytes": path.stat().st_size}


def review_times(times: list[float] | None, start: float | None,
                 end: float | None, count: int) -> list[float]:
    if times is not None:
        if start is not None or end is not None:
            raise ValueError("Use times OR start/end/count")
        values = [float(t) for t in times]
    else:
        if start is None or end is None or not 2 <= count <= 16:
            raise ValueError("A range requires start, end and count between 2 and 16")
        if end <= start:
            raise ValueError("end must be greater than start")
        values = [start + (end - start) * i / (count - 1) for i in range(count)]
    if not 1 <= len(values) <= 16 or any(not math.isfinite(t) or t < 0 for t in values):
        raise ValueError("Provide 1-16 finite, nonnegative sample times")
    return values


def preview_plan(width, height, count, *, purpose, available, roi=None, max_width=1600,
                 force_native=False, downsample=1, layer_id=0):
    """Budget raw RGBA before dispatch. A preview-width limit only affects postprocessing."""
    if purpose not in ("motion", "detail", "source"):
        raise ValueError("purpose must be motion, detail or source")
    if not 1 <= count <= 16 or not 1 <= downsample <= 16:
        raise ValueError("invalid preview count or downsample")
    if roi and (len(roi) != 4 or not all(type(x) is int for x in roi) or
                not 0 <= roi[0] < roi[2] <= width or not 0 <= roi[1] < roi[3] <= height):
        raise ValueError("invalid ROI in composition pixels")
    if (roi and (layer_id or downsample != 1)) or (purpose != "motion" and downsample != 1):
        raise ValueError("detail and ROI require full resolution; layer ROI is unsupported")
    if purpose == "source" and (roi or force_native or layer_id):
        raise ValueError("source PNG requires whole-composition capture")
    if (roi or force_native or layer_id or downsample != 1) and not available:
        raise ValueError("native_preview_unavailable")
    w, h = (roi[2]-roi[0], roi[3]-roi[1]) if roi else (width, height)
    if roi and (w > 4096 or h > 4096):
        raise ValueError("select a detail region up to 4096 pixels per side")
    native = available and purpose != "source" and (purpose == "motion" or bool(roi) or force_native or bool(layer_id))
    factor = downsample
    budget = 32 * 1024 * 1024
    def size():
        return math.ceil(w/factor) * math.ceil(h/factor) * 4
    if native and not roi and downsample == 1 and purpose == "motion" and not force_native:
        while factor < 16 and (size()*count > budget or math.ceil(max(w,h)/factor) > min(max_width, 960)):
            factor += 1
    limit = budget // size() if native else count
    if not limit:
        raise ValueError("frame exceeds native budget; use a smaller ROI or source PNG")
    return dict(purpose=purpose, native=native, downsample=factor, batchSize=min(count,limit),
                maxWidth=max(320,w) if roi else max_width, roi=roi,
                rawBytesPerFrame=size() if native else None)


def composition_state(ae, comp_id):
    if type(comp_id) is not int or comp_id < 0:
        raise ValueError("invalid comp_id")
    return json.loads(ae.run_jsx("""(function(id){
        var p=app.project,c=id?p.itemByID(id):p.activeItem;
        if(!(c instanceof CompItem))throw Error("no_target_comp");
        return JSON.stringify({project:p.file?p.file.fsName:null,rootId:p.rootFolder.id,revision:p.revision,dirty:p.dirty,
          activeId:p.activeItem?p.activeItem.id:null,compId:c.id,width:c.width,height:c.height,
          duration:c.duration,time:c.time,step:c.frameDuration,workArea:[c.workAreaStart,c.workAreaDuration]});
    })(%d)""" % comp_id))


def capture_frames(ae: Any, *, times: list[float] | None = None,
                   start: float | None = None, end: float | None = None,
                   count: int = 6, max_width: int = 1600,
                   grid_max_side: int = 1600, comp_id: int = 0, native: bool = False,
                   downsample: int = 1, roi: list[int] | None = None, layer_id: int = 0,
                   sampling: str | None = None, display: bool = False, sheets=None,
                   purpose: str | None = None, state: dict | None = None) -> dict[str, Any]:
    if sampling is not None:
        if sampling not in {"work_area", "markers"} or times is not None or start is not None or end is not None or not 2 <= count <= 16:
            raise ValueError("Use work_area or markers with count 2..16 and no explicit times")
        q=json.dumps([comp_id,sampling,count],allow_nan=False)
        chosen=json.loads(ae.run_jsx("""(function(q){
            var c=q[0]?app.project.itemByID(q[0]):app.project.activeItem,t=[];
            if(!(c instanceof CompItem))throw Error("no_target_comp");
            if(q[1]==="markers"){for(var i=1;i<=Math.min(q[2],c.markerProperty.numKeys);i++)t.push(c.markerProperty.keyTime(i));}
            else {var first=Math.round(c.workAreaStart/c.frameDuration),last=Math.max(first,Math.round((c.workAreaStart+c.workAreaDuration)/c.frameDuration)-1);
            for(var i=0;i<q[2];i++)t.push(Math.round(first+(last-first)*i/(q[2]-1))*c.frameDuration);}
            return JSON.stringify([c.id,t]);})(%s)"""%q))
        comp_id,times=chosen
    values = review_times(times, start, end, count)
    if not 320 <= max_width <= 4096 or not 320 <= grid_max_side <= 2048:
        raise ValueError("max_width must be 320-4096; grid_max_side must be 320-2048")
    require_enabled()
    tiles=[]
    plan = None
    if purpose is not None:
        state = state or composition_state(ae, comp_id)
        comp_id = state["compId"]
        available = "render_frames" in ae.health.get("features", {}).get("nativeOperations", [])
        plan = preview_plan(state["width"], state["height"], len(values), purpose=purpose,
                            available=available, roi=roi, max_width=max_width,
                            downsample=downsample, layer_id=layer_id, force_native=native or display)
        native, downsample, max_width = plan["native"], plan["downsample"], plan["maxWidth"]
    size = plan["batchSize"] if plan else len(values)
    frames = []
    for offset in range(0, len(values), size):
        require_enabled()
        frames.extend(batch_preview(ae, values[offset:offset+size], comp_id=comp_id,
                                    max_width=max_width, downsample=downsample, roi=roi,
                                    layer_id=layer_id, native=native, display=display, tiles=tiles))
    if size < len(values) and composition_state(ae, comp_id) != state:
        raise RuntimeError("project_changed_during_capture")
    require_enabled()
    if len(frames)!=len(values) or any((x["compId"],x["width"],x["height"])!=(frames[0]["compId"],frames[0]["width"],frames[0]["height"]) for x in frames):
        raise RuntimeError("inconsistent frame batch")
    columns = math.ceil(math.sqrt(len(frames)))
    rows = math.ceil(len(frames) / columns)
    cell_w = grid_max_side // columns
    cell_h = grid_max_side // rows
    # Keep the source aspect ratio; cell coordinates refer to the returned grid.
    image_h = max(1, cell_h - 26)
    aspect = frames[0]["previewHeight"] / frames[0]["previewWidth"]
    cell_h = min(cell_h, math.ceil(cell_w * aspect) + 26)
    image_h = cell_h - 26
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), "#202024")
    draw = ImageDraw.Draw(sheet)
    cells = []
    for index, frame in enumerate(frames):
        x, y = (index % columns) * cell_w, (index // columns) * cell_h
        if tiles:
            tile=tiles[index]
        else:
            with Image.open(frame["path"]) as source:
                tile = source.convert("RGBA")
        tile.thumbnail((cell_w, image_h), Image.Resampling.LANCZOS)
        px, py = x + (cell_w - tile.width) // 2, y + 26 + (image_h - tile.height) // 2
        sheet.paste(tile, (px, py), tile)
        draw.text((x + 6, y + 6), f"{index + 1} | {frame['time']:.4f}s", fill="white")
        cells.append({"index": index, "time": frame["time"], "x": px, "y": py,
                      "width": tile.width, "height": tile.height})
    if sheets is not None:sheets.append(sheet)
    grid = {**_artifact(sheet, "grid"), "columns": columns, "rows": rows, "cells": cells}
    capture_id = uuid.uuid4().hex
    result = {"ok": True, "captureId": capture_id, "frames": frames, "grid": grid,
              "note": "Preview pixels may be resized and converted to 8-bit."}
    if plan:
        result["previewPlan"] = {**plan, "batches": math.ceil(len(values)/size)}
    manifest = preview_root() / f"capture-{capture_id}.json"
    manifest.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def stored_frame(capture_id: str, index: int) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", capture_id):
        raise ValueError("Invalid capture ID")
    root = preview_root().resolve()
    manifest = root / f"capture-{capture_id}.json"
    if manifest.resolve().parent != root:
        raise ValueError("Capture manifest escaped preview root")
    record = json.loads(manifest.read_text(encoding="utf-8"))
    if not 0 <= index < len(record["frames"]):
        raise ValueError("Frame index is out of range (zero-based)")
    frame = record["frames"][index]
    path = Path(frame["path"]).resolve()
    if path.parent != root or path.suffix.lower() != ".png":
        raise ValueError("Frame path escaped preview root")
    if _digest(path) != frame["sha256"]:
        raise ValueError("Captured frame changed on disk; capture it again")
    return frame


def compare_frames(capture_a: str, index_a: int, capture_b: str, index_b: int,
                   threshold: int = 8, reference_path: str | None = None) -> dict[str, Any]:
    if not 0 <= threshold <= 255:
        raise ValueError("threshold must be 0-255")
    a = stored_frame(capture_a, index_a)
    if reference_path:
        if capture_b or index_b:
            raise ValueError("Choose one reference image or one stored frame")
        b = {"path":reference_path,"time":0}
    else:
        b = stored_frame(capture_b, index_b)
    with Image.open(a["path"]) as image:
        left = image.convert("RGBA")
    with Image.open(b["path"]) as image:
        if reference_path and (image.format not in ("PNG","JPEG","WEBP","TIFF") or image.width*image.height>64000000):
            raise ValueError("Unsupported or oversized reference image")
        from PIL import ImageOps
        right = ImageOps.exif_transpose(image).convert("RGBA") if reference_path else image.convert("RGBA")
    if reference_path and right.size != left.size:
        if abs(right.width/right.height-left.width/left.height) > .005:
            raise ValueError("Reference aspect ratio differs; crop to match the composition")
        right = right.resize(left.size,Image.Resampling.LANCZOS)
    if left.size != right.size:
        raise ValueError("Frame dimensions differ; recapture using the same max_width")
    # Ignore invisible RGB noise: compare appearance over black plus alpha.
    black = Image.new("RGBA", left.size, (0, 0, 0, 255))
    visible_a = Image.alpha_composite(black, left).convert("RGB")
    visible_b = Image.alpha_composite(black, right).convert("RGB")
    total = left.width * left.height
    native=_rust_encoder()
    if native is not None and hasattr(native,"pixel_diff"):
        heat,changed,summed,peak,bbox=native.pixel_diff(left.tobytes(),right.tobytes(),left.width,threshold)
        maximum=Image.frombytes("L",left.size,heat)
        mean=summed/(total*4)
        if bbox is not None:bbox=tuple(bbox)
    else:
        delta = ImageChops.difference(visible_a, visible_b)
        channels = list(delta.split()) + [ImageChops.difference(left.getchannel("A"), right.getchannel("A"))]
        maximum = channels[0]
        for channel in channels[1:]:
            maximum = ImageChops.lighter(maximum, channel)
        mask = maximum.point(lambda value: 255 if value > threshold else 0)
        changed = mask.histogram()[255]
        mean=sum(ImageStat.Stat(c).mean[0] for c in channels)/4
        peak=maximum.getextrema()[1]
        bbox=mask.getbbox()
    heatmap = Image.merge("RGB", (maximum, Image.new("L", left.size), Image.new("L", left.size)))
    side = Image.new("RGB", (left.width * 2, left.height + 26), "#202024")
    side.paste(visible_a, (0, 26))
    side.paste(visible_b, (left.width, 26))
    draw = ImageDraw.Draw(side)
    draw.text((6, 6), f"A | {a['time']:.4f}s", fill="white")
    draw.text((left.width + 6, 6), ("Reference" if reference_path else f"B | {b['time']:.4f}s"), fill="white")
    return {"ok": True, "a": {"captureId": capture_a, "index": index_a},
            "b": ({"reference":reference_path} if reference_path else {"captureId":capture_b,"index":index_b}), "threshold": threshold,
            "changedPixels": changed, "totalPixels": total, "changedRatio": changed / total,
            "meanAbsDiff": mean,
            "maxAbsDiff": peak, "bbox": bbox,
            "metricWidth": left.width, "metricHeight": left.height,
            "metricSpace": "8-bit preview pixels: RGB appearance over black plus alpha; bbox is [left,top,right,bottom), null if unchanged",
            "diff": _artifact(heatmap, "diff"), "sideBySide": _artifact(side, "compare")}


def inline_png(path: str, max_side: int = 2048, max_bytes: int = 3_000_000) -> bytes:
    """Bound response bytes without altering full-size artifacts on disk."""
    with Image.open(path) as source:
        image = source.copy()
    image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    while True:
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        data = stream.getvalue()
        if len(data) <= max_bytes:
            return data
        if max(image.size) <= 256:
            raise ValueError("Preview cannot fit inline image budget; use artifact path")
        image.thumbnail((max(1, int(image.width * .75)), max(1, int(image.height * .75))), Image.Resampling.LANCZOS)


def single_capture(frame):
    capture_id = uuid.uuid4().hex
    (preview_root()/f"capture-{capture_id}.json").write_text(json.dumps({"frames":[frame]},ensure_ascii=False),encoding="utf8")
    return {**frame,"captureId":capture_id}
