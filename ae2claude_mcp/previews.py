"""Managed real-comp frame previews for MCP image responses."""
from __future__ import annotations

import json
import hashlib
from collections import OrderedDict
from functools import cache
from threading import Lock
import math
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, NamedTuple

from ae_bridge import AEBridge


def preview_root() -> Path:
    root = Path(os.environ.get("AE2CLAUDE_PREVIEW_ROOT", str(Path(tempfile.gettempdir()) / "ae2claude_previews")))
    root.mkdir(parents=True, exist_ok=True)
    return root


def prune_previews(*, max_age_hours: int = 24) -> int:
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    # PREVIEW_ROOT is configurable and may contain user reference images.
    # Only expire files bearing the prefixes produced by our preview pipeline.
    root = preview_root()
    patterns = ("frame-*.png", "grid-*.png", "diff-*.png", "compare-*.png",
                "capture-*.json", "model-*.webp", "ae-ui-*.png", "impact56-*.json", "impact56-*.png",
                "motion55-*.bin", "probe55-*.npy", "review55-*.json", "review55-*.html")
    for path in (path for pattern in patterns for path in root.glob(pattern)):
        try:
            if path.name.startswith("impact56-") and not re.fullmatch(
                    r"impact56-[a-f0-9]{32}(?:\.json|-\d{1,2}-(?:base|noise)\.png)", path.name):
                continue
            if path.name.startswith(("motion55-","probe55-","review55-")) and not re.fullmatch(
                    r"(?:motion55-[a-f0-9]{32}\.bin|probe55-[a-f0-9]{32}\.npy|review55-[a-f0-9]{32}\.(?:json|html))",
                    path.name):
                continue
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


_last_prune = OrderedDict()
_prune_lock = Lock()


def prune_if_due() -> None:
    root = preview_root().resolve()
    now = time.monotonic()
    with _prune_lock:
        if root in _last_prune and now - _last_prune[root] < 300:
            return
        _last_prune[root] = now
        _last_prune.move_to_end(root)
        if len(_last_prune) > 16:
            _last_prune.popitem(last=False)
    prune_previews()


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_END = bytes.fromhex("0000000049454e44ae426082")


def _wait_for_complete_file(path: Path, timeout_seconds: float = 30.0) -> int:
    """AE may return before its PNG writer has created or finished the file."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with path.open("rb") as source:
                if source.read(8) == _PNG_SIGNATURE:
                    size = source.seek(0, os.SEEK_END)
                    if size >= 45:
                        source.seek(-len(_PNG_END), os.SEEK_END)
                        if source.read() == _PNG_END:
                            return size
        except (FileNotFoundError, PermissionError):
            pass
        time.sleep(min(0.01, max(0, deadline - time.monotonic())))
    raise TimeoutError("AE preview PNG did not finish writing before timeout; render was not replayed")


@cache
def _rust_encoder():
    try:
        from . import _preview_png
    except ImportError:
        return None
    return _preview_png


def save_preview_png(image, output: Path) -> str:
    # Pillow handles EXIF and colour-key transparency using mode-specific rules.
    # An optional extension keeps source installations usable without a Rust compiler.
    native = _rust_encoder()
    if native is not None and "exif" not in image.info and "transparency" not in image.info:
        native.encode(output, image.tobytes(), image.width, image.height,
                      len(image.getbands()), image.info.get("icc_profile"))
        return "rust"
    image.save(output, format="PNG", compress_level=6)
    return "pillow"


def _optimize_preview(path: Path, max_width: int, deadline: float, destination: Path | None = None) -> tuple[int, int, int, str]:
    from PIL import Image
    max_width = max(320, min(max_width, 4096))
    destination = destination or path
    optimized = path.with_name(f"{path.stem}-optimized.png")
    try:
        with Image.open(path) as image:
            image.load()
            if image.width > max_width:
                ratio = max_width / image.width
                target = (max_width, max(1, round(image.height * ratio)))
                image.thumbnail(target, Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "RGBA"}:
                image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            width, height = image.size
            encoder = save_preview_png(image, optimized)
        while True:
            try:
                os.replace(optimized, destination)
                break
            except PermissionError as exc:
                # IEND may be visible before the Windows writer releases its handle.
                if getattr(exc, "winerror", None) not in (5, 32, 33) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
    finally:
        optimized.unlink(missing_ok=True)
    return width, height, destination.stat().st_size, encoder


def render_preview(
    ae: AEBridge,
    time_seconds: float | None = None,
    max_width: int = 1600,
    timeout_ms: int = 120_000,
) -> dict[str, Any]:
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 1 <= timeout_ms <= 120_000:
        raise ValueError("timeout_ms must be an integer from 1 to 120000")
    deadline = time.monotonic() + timeout_ms / 1000
    prune_if_due()
    if time_seconds is not None and (not math.isfinite(time_seconds) or time_seconds < 0):
        raise ValueError("time_seconds must be finite and nonnegative")
    output = preview_root() / f"frame-{uuid.uuid4().hex}.png"
    requested = "null" if time_seconds is None else repr(float(time_seconds))
    output_json = json.dumps(str(output), ensure_ascii=False)
    code = f"""
(function () {{
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) {{
        return JSON.stringify({{ok:false,error:"no_active_comp"}});
    }}
    var requested = {requested};
    var t = requested === null ? comp.time : requested;
    if (t < 0 || t > comp.duration) {{
        return JSON.stringify({{ok:false,error:"time_out_of_range",time:t,duration:comp.duration}});
    }}
    var out = new File({output_json});
    try {{
        comp.saveFrameToPng(t, out);
    }} catch (err) {{
        return JSON.stringify({{ok:false,error:String(err),line:err.line || null}});
    }}
    return JSON.stringify({{
        ok:true,path:out.fsName,comp:comp.name,compId:String(comp.id),
        time:t,width:comp.width,height:comp.height
    }});
}})();
"""
    raw = ae.run_jsx(code, timeout=timeout_ms)
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid preview response: {raw}") from exc
    if not result.get("ok"):
        raise RuntimeError(result.get("error", "preview_failed"))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Preview time budget exhausted; render was not replayed")
    _wait_for_complete_file(output, timeout_seconds=remaining)
    result["sourcePath"] = str(output)
    preview = output.with_name(f"{output.stem}-preview.png")
    preview_width, preview_height, size_bytes, encoder = _optimize_preview(output, max_width, deadline, preview)
    output = preview
    if time.monotonic() > deadline:
        raise TimeoutError("Preview time budget exhausted; render was not replayed")
    result["path"] = str(output)
    result["sizeBytes"] = size_bytes
    result["pngEncoder"] = encoder
    result["previewWidth"] = preview_width
    result["previewHeight"] = preview_height
    result["sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
    return result


class _EncodedPreview(NamedTuple):
    png: bytes
    width: int
    height: int
    encoder: str
    digest: str
    rgba: bytes | None


# Retain at most 16 entries of 4 MiB each. Each capture writes its own
# artifact so modifying a returned file cannot corrupt a future cache hit.
_native_previews = OrderedDict()
_cache_lock = Lock()


def _native_thumbnail(record, max_width, path, tiles):
    import base64
    import zlib
    from PIL import Image

    width, height = record["width"], record["height"]
    binary = "rgba" in record
    compressed = record["rgba"] if binary else base64.b64decode(record["rgbaZlib"], validate=True)
    # Some AE versions omit receipt IDs. The pixel payload also distinguishes
    # differently transformed views of the same host checkout.
    key = (width, height, max_width, binary, hashlib.sha256(compressed).digest())
    with _cache_lock:
        cached = _native_previews.get(key)
        if cached is not None:
            _native_previews.move_to_end(key)
    if cached is not None:
        path.write_bytes(cached.png)
        if tiles is not None:
            tiles.append(Image.frombytes("RGBA", (cached.width, cached.height), cached.rgba))
        return cached, True

    pixels = compressed if binary else zlib.decompress(compressed)
    if len(pixels) != width * height * 4:
        raise ValueError("incomplete native frame")
    image = Image.frombytes("RGBA", (width, height), pixels)
    if width > max_width:
        image.thumbnail((max_width, max(1, round(height * max_width / width))),
                        Image.Resampling.LANCZOS)
    if tiles is not None:
        tiles.append(image)
    encoder = save_preview_png(image, path)
    png = path.read_bytes()
    fits = len(png) + image.width * image.height * 4 <= 4 * 1024 * 1024
    preview = _EncodedPreview(png, image.width, image.height, encoder,
                              hashlib.sha256(png).hexdigest(), image.tobytes() if fits else None)
    if fits:
        with _cache_lock:
            _native_previews[key] = preview
            _native_previews.move_to_end(key)
            if len(_native_previews) > 16:
                _native_previews.popitem(last=False)
    return preview, False


def batch_preview(ae, times, *, comp_id=0, max_width=1600, downsample=1, roi=None,
                  layer_id=0, native=False, display=False, tiles=None):
    """Capture a single identified composition without moving its viewer or time."""
    prune_if_due()
    root = preview_root()
    frames = []
    if native:
        result = ae._native_request("render_frames", dict(comp_id=comp_id, layer_id=layer_id,
            times=times, downsample=downsample, roi=roi or [],display=display))
        if not result.get("ok"):
            raise RuntimeError(result.get("error", "native_render_failed"))
        for record in result["frames"]:
            path = root / f"frame-{uuid.uuid4().hex}.png"
            preview, reused = _native_thumbnail(record, max_width, path, tiles)
            frames.append(dict(
                compId=str(result["compId"]), comp=result["comp"], width=result["width"],
                height=result["height"], time=record["time"], path=str(path),
                previewWidth=preview.width, previewHeight=preview.height,
                sizeBytes=len(preview.png), pngEncoder=preview.encoder, sha256=preview.digest,
                reusedEncoding=reused, receiptId=record.get("receiptId"),
                colorSpace="AE view" if display else "AE working space",
                viewConverted=record.get("viewConverted", False),
            ))
        return frames
    if layer_id or roi or display or downsample != 1:
        raise ValueError("Layer, ROI and downsample require native preview")
    paths=[root/f"frame-{uuid.uuid4().hex}.png" for _ in times]
    payload=json.dumps(dict(id=comp_id,times=times,paths=list(map(str,paths))), allow_nan=False)
    code = """(function(q){
        var c=q.id?app.project.itemByID(q.id):app.project.activeItem;
        if(!(c instanceof CompItem))throw Error("no_target_comp");
        for(var i=0;i<q.times.length;i++)if(q.times[i]<0||q.times[i]>c.duration)throw Error("time_out_of_range");
        for(var i=0;i<q.times.length;i++)c.saveFrameToPng(q.times[i],new File(q.paths[i]));
        return JSON.stringify({comp:c.name,compId:String(c.id),width:c.width,height:c.height});
    })(%s)""" % payload
    deadline=time.monotonic()+110
    meta=json.loads(ae.run_jsx(code,timeout=110000))
    for t,path in zip(times,paths):
        _wait_for_complete_file(path,max(0,deadline-time.monotonic()))
        preview=path.with_name(path.stem+"-preview.png")
        w,h,size,encoder=_optimize_preview(path,max_width,deadline,preview)
        frames.append(dict(meta, time=t, sourcePath=str(path),path=str(preview),previewWidth=w,previewHeight=h,
            sizeBytes=size,pngEncoder=encoder,sha256=hashlib.sha256(preview.read_bytes()).hexdigest()))
    return frames
