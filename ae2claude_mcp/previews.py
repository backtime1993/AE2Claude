"""Managed real-comp frame previews for MCP image responses."""
from __future__ import annotations

import json
import hashlib
from functools import cache
import math
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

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
                "capture-*.json", "model-*.webp", "ae-ui-*.png")
    for path in (path for pattern in patterns for path in root.glob(pattern)):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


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


def _optimize_preview(path: Path, max_width: int, deadline: float) -> tuple[int, int, int, str]:
    from PIL import Image
    max_width = max(320, min(max_width, 4096))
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
                os.replace(optimized, path)
                break
            except PermissionError as exc:
                # IEND may be visible before the Windows writer releases its handle.
                if getattr(exc, "winerror", None) not in (5, 32, 33) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
    finally:
        optimized.unlink(missing_ok=True)
    return width, height, path.stat().st_size, encoder


def render_preview(
    ae: AEBridge,
    time_seconds: float | None = None,
    max_width: int = 1600,
    timeout_ms: int = 120_000,
) -> dict[str, Any]:
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 1 <= timeout_ms <= 120_000:
        raise ValueError("timeout_ms must be an integer from 1 to 120000")
    deadline = time.monotonic() + timeout_ms / 1000
    prune_previews()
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
    preview_width, preview_height, size_bytes, encoder = _optimize_preview(output, max_width, deadline)
    if time.monotonic() > deadline:
        raise TimeoutError("Preview time budget exhausted; render was not replayed")
    result["path"] = str(output)
    result["sizeBytes"] = size_bytes
    result["pngEncoder"] = encoder
    result["previewWidth"] = preview_width
    result["previewHeight"] = preview_height
    result["sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
    return result
