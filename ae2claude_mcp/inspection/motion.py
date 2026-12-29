"""Frame-contiguous local inspection. Cache is a hint validated against AE's video timestamp."""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import zlib
from typing import Annotated

import numpy as np
from pydantic import Field, model_validator

from ae_native_protocol import frame_digest

from ..previews import preview_root, prune_if_due
from .host import (
    Frame,
    Region,
    Target,
    check_region,
    native,
    require_enabled,
    state,
    verify,
)
from .pixels import preview, unpack

Token = Annotated[str, Field(pattern="^[0-9a-f]{32}$")]
_CACHE_BYTES = 96 * 1024**2
_META_BYTES = 1024**2


class Changes(Target):
    ranges: Annotated[
        list[Annotated[list[Frame], Field(min_length=2, max_length=2)]],
        Field(min_length=1, max_length=512),
    ]
    since: Token | None = None


class Motion(Target):
    start_frame: Frame
    end_frame: Frame
    max_side: Annotated[int, Field(ge=64, le=960)] = 480
    roi: Region | None = None
    loop: bool = False
    trace_flashes: bool = True
    use_cache: bool = True
    since_cache: Token | None = None
    track_points: Annotated[
        list[Annotated[list[float], Field(min_length=2, max_length=2)]], Field(max_length=16)
    ] = []

    @model_validator(mode="after")
    def validate_range(self):
        if not 1 <= self.end_frame - self.start_frame < 512:
            raise ValueError("use 2..512 consecutive frames, including the last frame")
        check_region(self.roi)
        if self.since_cache and not self.use_cache:
            raise ValueError("a baseline requires use_cache=true")
        return self


def _changes(ae, s, ranges, since):
    spans = []
    for a, b in ranges:
        start = a * s["step"]
        if b < a or b * s["step"] >= s["duration"] - 1e-8:
            raise ValueError("invalid inclusive video range")
        spans.append([start, min(s["duration"], (b + 1) * s["step"]) - start])
    data = native(ae, "render_changes", comp_id=s["compId"], ranges=spans, since=since or "")
    if len(data["changed"]) != len(spans) or not all(type(b) is bool for b in data["changed"]):
        raise RuntimeError("incomplete change status")
    return data


def changes(ae, q: Changes):
    s = state(ae, q.comp_id)
    data = _changes(ae, s, q.ranges, q.since)
    verify(ae, s)
    return {
        **data,
        "compId": q.comp_id,
        "ranges": q.ranges,
        "scope": "Inclusive frame ranges. Video invalidation only. A changed range may still look identical.",
    }


def _save_cache(manifest, arrays):
    body = json.dumps(manifest, allow_nan=False, separators=(",", ":")).encode()
    if len(body) > _META_BYTES:
        raise ValueError("motion cache metadata budget")
    data = struct.pack("<I", len(body)) + body + zlib.compress(memoryview(arrays).cast("B"), 1)
    key = hashlib.sha256(data).hexdigest()[:32]
    path = preview_root() / ("motion55-" + key + ".bin")
    with path.open("xb") as fh:
        fh.write(data)
    return key


def _load_cache(key, identity, shape):
    if not key:
        return None, "new"
    path = preview_root() / ("motion55-" + key + ".bin")
    try:
        if path.is_symlink() or path.stat().st_size > _CACHE_BYTES + 2 * _META_BYTES:
            return None, "invalid_size"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest()[:32] != key:
            return None, "hash_mismatch"
        (n,) = struct.unpack("<I", data[:4])
        if n > _META_BYTES:
            return None, "invalid_metadata"
        meta = json.loads(data[4 : 4 + n])
        if meta["identity"] != identity:
            return None, "different_request_or_host"
        if identity.get("version") == 3:
            fingerprints = meta["fingerprints"]
            if (
                not isinstance(fingerprints, list)
                or len(fingerprints) != shape[0]
                or any(not re.fullmatch("[0-9a-f]{64}", value) for value in fingerprints)
                or not re.fullmatch("[0-9a-f]{32}", meta["token"])
                or len(meta["pairs"]) != shape[0] - 1
            ):
                return None, "invalid_metadata"
        size = math.prod(shape)
        if size > _CACHE_BYTES:
            return None, "too_large"
        decoder = zlib.decompressobj()
        raw = decoder.decompress(data[4 + n :], size + 1)
        if len(raw) != size or not decoder.eof or decoder.unused_data:
            return None, "incomplete"
        return (meta, np.frombuffer(raw, np.uint8).reshape(shape).copy()), "valid"
    except (ValueError, OSError, TypeError, KeyError, struct.error, zlib.error):
        return None, "expired_or_invalid"


def _lk(a, b, pts):
    """Keep only forward tracks whose reverse pass returns to the original feature."""
    import cv2

    size = np.array([a.shape[1], a.shape[0]], np.float32)
    empty = np.zeros(len(pts), dtype=bool)
    nxt, status, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None, winSize=(17, 17), maxLevel=3)
    if nxt is None:
        return pts, empty
    prev, ok, _ = cv2.calcOpticalFlowPyrLK(b, a, nxt, None, winSize=(17, 17), maxLevel=3)
    if prev is None:
        return pts, empty
    good = (
        (status.ravel() == 1)
        & (ok.ravel() == 1)
        & (np.linalg.norm(pts - prev, axis=2).ravel() < 1.5)
        & ((nxt >= 0) & (nxt < size)).all(axis=(1, 2))
    )
    return nxt, good


def _track(arrays, q, scale):
    """Track explicit screen-space points. A lost track ends instead of drifting to another feature."""
    import cv2

    if not q.track_points:
        return []
    origin = np.array(q.roi[:2] if q.roi else [0, 0], dtype=float)
    pts = (np.asarray(q.track_points) - origin) / scale
    if not ((pts >= 0) & (pts < [arrays.shape[2], arrays.shape[1]])).all():
        raise ValueError("track points must lie in the selected region")
    tracks = [{"index": i, "positions": [v], "lostAt": None} for i, v in enumerate(q.track_points)]
    active = list(range(len(pts)))
    pts = pts.astype(np.float32).reshape(-1, 1, 2)
    a = cv2.cvtColor(arrays[0], cv2.COLOR_RGBA2GRAY)
    for i in range(1, len(arrays)):
        if not active:
            break
        require_enabled()
        b = cv2.cvtColor(arrays[i], cv2.COLOR_RGBA2GRAY)
        nxt, good = _lk(a, b, pts)
        for k, index in enumerate(active):
            if good[k]:
                pos = nxt[k, 0] * scale + origin
                tracks[index]["positions"].append(np.round(pos, 4).tolist())
            else:
                tracks[index]["lostAt"] = q.start_frame + i
        pts = nxt[good]
        active = [index for k, index in enumerate(active) if good[k]]
        a = b
    return tracks


def _match(a, b):
    """Subpixel registration from trackable corners. Reject weak or inconsistent matches."""
    import cv2

    pts = cv2.goodFeaturesToTrack(a, maxCorners=96, qualityLevel=0.012, minDistance=5)
    if pts is None or len(pts) < 3:
        return {"tracks": 0}
    nxt, good = _lk(a, b, pts)
    if good.sum() < 3:
        return {"tracks": int(good.sum())}
    affine, mask = cv2.estimateAffinePartial2D(
        pts[good], nxt[good], method=cv2.RANSAC, ransacReprojThreshold=1.75
    )
    if affine is None or not np.isfinite(affine).all():
        return {"tracks": int(good.sum())}
    return {
        "tracks": int(good.sum()),
        "inliers": int(mask.sum()),
        "matrix": affine.tolist(),
        "scale": math.hypot(*affine[0, :2]),
        "degrees": math.degrees(math.atan2(affine[1, 0], affine[0, 0])),
    }


def _contours(alpha):
    import cv2

    mask = (alpha > 8).astype(np.uint8)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions = sorted((list(cv2.boundingRect(c)) for c in contours), key=lambda r: -r[2] * r[3])
    return {"count": len(regions), "largestXYWH": regions[:4]}


def pair(first, second, scale):
    import cv2

    a = cv2.cvtColor(first, cv2.COLOR_RGBA2GRAY)
    b = cv2.cvtColor(second, cv2.COLOR_RGBA2GRAY)
    aa, ab = first[..., 3], second[..., 3]
    delta = cv2.absdiff(first, second).max(axis=2)
    mean = float(delta.mean() / 255)
    match = {"tracks": 0}
    vector = [0.0, 0.0]
    q95 = 0.0
    if mean > 0:
        match = _match(a, b)
        flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 15, 3, 5, 1.1, 0)
        magnitude = np.linalg.norm(flow, axis=2)
        moving = magnitude > 0.18
        if moving.any():
            vector = np.median(flow[moving], axis=0).astype(float).tolist()
        q95 = float(np.percentile(magnitude, 95))
    opened = (aa > 247) & (ab < 8)
    return {
        "meanDelta": round(mean, 7),
        "lumaJump": round(float((b.mean() - a.mean()) / 255), 6),
        "changedRatio": round(float((delta > 6).mean()), 6),
        "flow": [round(v * scale[i], 4) for i, v in enumerate(vector)],
        "p95MotionPx": round(q95 * max(scale), 4),
        "registration": match,
        "openedAlphaRatio": round(float(opened.mean()), 7),
        "alphaContours": _contours(ab) if opened.any() else None,
    }


def assess(pairs, first_frame, loop_pair=None):
    """Report evidence, never turn a deliberate hold or a cut into a hard error."""
    findings = []
    speeds = np.array([max(p["p95MotionPx"], math.hypot(*p["flow"])) for p in pairs])
    typical = float(np.median(speeds))
    delta = np.array([p["meanDelta"] for p in pairs])
    for i, p in enumerate(pairs):
        f = i + first_frame + 1

        def flag(reason):
            findings.append({"frame": f, "reason": reason})

        if p["meanDelta"] == 0 and (i == 0 or delta[i - 1] != 0):
            end = i + 1
            while end < len(pairs) and delta[end] == 0:
                end += 1
            findings.append({"frame": f, "through": first_frame + end, "reason": "hold_or_duplicate"})
        if p["openedAlphaRatio"] > 0.002:
            flag("new_transparent_area")
        if p["changedRatio"] > 0.7 and p["meanDelta"] > 0.18:
            flag("cut_or_flash")
        if speeds[i] > max(typical * 3, typical + 3):
            flag("motion_spike")
        if i:
            prev = pairs[i - 1]
            x, y = prev["flow"], p["flow"]
            product = math.hypot(*x) * math.hypot(*y)
            if product > 1 and (x[0] * y[0] + x[1] * y[1]) / product < -0.82:
                flag("direction_reversal")
            if abs(p["lumaJump"]) > 0.12 and prev["lumaJump"] * p["lumaJump"] < -0.014:
                flag("brightness_reversal")
    if loop_pair and loop_pair["meanDelta"] > max(0.01, float(np.median(delta)) * 2.5):
        findings.append({"frame": first_frame, "reason": "possible_loop_seam"})
    return findings


def _frames(ae, s, indices, first, roi, factor, target, hashes, reuse):
    import cv2

    # AE can conservatively invalidate an entire shot for a one-frame edit.
    # Skip transfer only on a byte-for-byte match, and reuse optical flow only
    # for identical analysis pixels on *both* sides of a pair.
    remote = reuse and ae.health.get("features", {}).get("frameDigest") == "sha256-size-rgba/1"
    matched, dirty, received = [], set(), []
    w, h = s["width"], s["height"]
    if roi:
        w, h = roi[2] - roi[0], roi[3] - roi[1]
    size = math.ceil(w / factor) * math.ceil(h / factor) * 4
    group = min(16, (32 * 1024**2) // size)
    if group == 0:
        raise ValueError("ROI exceeds native frame budget, select a smaller region")
    for offset in range(0, len(indices), group):
        chunk = indices[offset : offset + group]
        times = [(first + i) * s["step"] for i in chunk]
        options = {"known_hashes": [hashes[i] for i in chunk]} if remote else {}
        result = native(
            ae,
            "render_frames",
            comp_id=s["compId"],
            times=times,
            roi=roi or [],
            downsample=factor,
            **options,
        )
        if len(result["frames"]) != len(chunk) or result["compId"] != s["compId"]:
            raise RuntimeError("incomplete motion capture")
        for i, t, row in zip(chunk, times, result["frames"]):
            width, height = row["width"], row["height"]
            if (
                not math.isfinite(row["time"])
                or abs(row["time"] - t) > 1e-6
                or type(width) is not int
                or type(height) is not int
                or width <= 0
                or height <= 0
            ):
                raise ValueError("unexpected sample time or dimensions")
            if "unchangedSha256" in row:
                if not remote or row["unchangedSha256"] != hashes[i] or "rgbaZlib" in row:
                    raise ValueError("invalid unchanged frame confirmation")
                matched.append(i)
                continue
            raw = row["rgba"] if "rgba" in row else unpack(row["rgbaZlib"], width * height * 4)
            if len(raw) != width * height * 4:
                raise ValueError("incomplete native frame")
            received.append(i)
            if hashes is not None:
                digest = frame_digest(width, height, raw)
                if reuse and hashes[i] == digest:
                    continue
                hashes[i] = digest
            rgba = np.frombuffer(raw, np.uint8).reshape(height, width, 4)
            # Resize premultiplied pixels so hidden RGB never bleeds into contours.
            rgba = rgba.copy()
            rgba[..., :3] = ((rgba[..., :3].astype(np.uint16) * rgba[..., 3:4] + 127) // 255).astype(
                np.uint8
            )
            if (width, height) != (target.shape[2], target.shape[1]):
                rgba = cv2.resize(
                    rgba, (target.shape[2], target.shape[1]), interpolation=cv2.INTER_AREA
                )
            if not reuse or not np.array_equal(target[i], rgba):
                target[i] = rgba
                dirty.add(i)
    return dirty, received, matched


def _ranges(indices, start):
    spans = []
    for i in sorted(indices):
        frame = start + i
        if spans and spans[-1][1] + 1 == frame:
            spans[-1][1] = frame
        else:
            spans.append([frame, frame])
    return spans


_FLASH = """
var c=p.itemByID(q.comp);
if(!(c instanceof CompItem))throw Error("missing_comp");
var out=[],keys=0,limit=false,scanned=0,fd=c.frameDuration;
function hit(layer,kind,t,value){
  var f=t/fd, base=Math.round(f);
  for(var n=base-2;n<=base+2;n++){
    if(!q.frames[String(n)] || Math.abs(n-f)>2.000001)continue;
    if(out.length>=256){limit=true;return;}
    out.push({frame:n,layerId:layer.id,index:layer.index,name:String(layer.name).slice(0,128),
      enabled:layer.enabled,kind:kind,eventFrame:f,offset:f-n,opacity:value});
  }
}
for(var i=1;i<=c.numLayers;i++){
  if(i>2000 || out.length>=256){limit=true;break;}
  var l=c.layer(i);scanned++;
  hit(l,"in",l.inPoint,null);hit(l,"out",l.outPoint,null);
  var tr=l.property("ADBE Transform Group"),op=tr?tr.property("ADBE Opacity"):null;
  if(!op)continue;
  for(var k=1;k<=op.numKeys;k++){
    if(keys>=10000 || out.length>=256){limit=true;break;}
    keys++;
    hit(l,"opacity",op.keyTime(k),op.keyValue(k));
  }
}
return JSON.stringify({ok:true,candidates:out,truncated:limit,layersScanned:scanned,keysScanned:keys});
"""


def flash_sources(ae, comp_id, findings):
    from .host import jsx

    # A bright pulse is the frame between the rising and falling edges.
    frames = sorted({r["frame"] - int(r["reason"] == "brightness_reversal")
                     for r in findings if r["reason"] in ("cut_or_flash", "brightness_reversal")})
    if not frames:
        return {"frames": [], "candidates": [], "truncated": False}
    result = jsx(ae, _FLASH, comp=comp_id, frames={str(i):True for i in frames[:64]})
    result["frames"] = frames[:64]
    result["truncated"] = result["truncated"] or len(frames) > 64
    result["scope"] = "Nearest layer boundaries and opacity keys within two frames. Candidates, not causal proof."
    result["candidates"].sort(key=lambda row: (row["frame"], abs(row["offset"]), row["index"]))
    return result

def analyze(ae, q: Motion):
    require_enabled()
    prune_if_due()
    before = state(ae, q.comp_id, q.start_frame, q.end_frame)
    w, h = before["width"], before["height"]
    check_region(q.roi, w, h)
    if q.roi:
        w, h = q.roi[2] - q.roi[0], q.roi[3] - q.roi[1]
    if min(w, h) < 8:
        raise ValueError("motion analysis requires at least 8x8 pixels")
    count = q.end_frame - q.start_frame + 1
    left, top = q.roi[:2] if q.roi else (0, 0)
    if any(not (left <= x < left + w and top <= y < top + h) for x, y in q.track_points):
        raise ValueError("track points must lie in the selected region")
    ratio = min(1, q.max_side / max(w, h), math.sqrt(_CACHE_BYTES / (count * w * h * 4)) * 0.99)
    ow, oh = max(1, math.floor(w * ratio)), max(1, math.floor(h * ratio))
    if min(ow, oh) < 8:
        raise ValueError("region too narrow for optical flow")
    factor = 1 if q.roi else min(16, max(1, math.floor(1 / ratio)))
    shape = count, oh, ow, 4
    import cv2

    identity = {
        "version": 3,
        "opencv": cv2.__version__,
        "session": ae.health.get("sessionId"),
        "project": before["project"],
        "compId": q.comp_id,
        "size": [w, h],
        "step": before["step"],
        "duration": before["duration"],
        "shape": list(shape),
        "options": q.model_dump(exclude={"since_cache", "use_cache", "track_points", "trace_flashes"}),
    }
    can_cache = bool(
        q.use_cache
        and identity["session"]
        and "render_changes" in ae.health.get("features", {}).get("nativeOperations", [])
    )
    baseline, reason = (
        _load_cache(q.since_cache, identity, shape) if can_cache else (None, "disabled_or_unavailable")
    )
    meta, arrays = baseline if baseline else ({}, np.empty(shape, dtype=np.uint8))
    ranges = [[i, i] for i in range(q.start_frame, q.end_frame + 1)]
    changed = _changes(ae, before, ranges, meta.get("token")) if can_cache else None
    if changed and not changed["baselineValid"] and baseline:
        reason = "host_expired"
    reuse = bool(baseline and changed and changed["baselineValid"])
    indices = [i for i in range(count) if not reuse or changed["changed"][i]]
    fingerprints = meta["fingerprints"] if reuse else ([""] * count if can_cache else None)
    dirty, received, matched = _frames(
        ae, before, indices, q.start_frame, q.roi, factor, arrays, fingerprints, reuse
    )
    verify(ae, before)
    scale = w / ow, h / oh
    pairs = []
    reused_pairs = 0
    for i in range(1, count):
        require_enabled()
        if i - 1 in dirty or i in dirty:
            row = pair(arrays[i - 1], arrays[i], scale)
        else:
            row = meta["pairs"][i - 1]
            reused_pairs += 1
        pairs.append({**row, "frame": i + q.start_frame})
    seam = None
    if q.loop:
        seam = pair(arrays[-1], arrays[0], scale) if {0, count - 1} & dirty else meta["seam"]
    findings = assess(pairs, q.start_frame, seam)
    sources = None
    if q.trace_flashes and hasattr(ae, "run_jsx"):
        sources = flash_sources(ae, q.comp_id, findings)
        if sources["frames"]:
            verify(ae, before)
    key = None
    if can_cache:
        key = (
            q.since_cache
            if not indices
            else _save_cache(
                {
                    "identity": identity,
                    "pairs": pairs,
                    "seam": seam,
                    "token": changed["token"],
                    "fingerprints": fingerprints,
                },
                arrays,
            )
        )
    chosen = sorted({0, count - 1, *[r["frame"] - q.start_frame for r in findings[:4]]})
    strip = np.concatenate([arrays[i, ..., :3] for i in chosen], axis=1)
    tracks = _track(arrays, q, scale)
    return {
        "ok": True,
        "compId": q.comp_id,
        "startFrame": q.start_frame,
        "endFrame": q.end_frame,
        "tracks": tracks,
        "firstAlphaContours": _contours(arrays[0, ..., 3]),
        "lastAlphaContours": _contours(arrays[-1, ..., 3]),
        "frames": count,
        "pairs": pairs,
        "loopPair": seam,
        "findings": findings,
        "flashSources": sources,
        "analysisSize": [ow, oh],
        "roi": q.roi,
        "frameStep": before["step"],
        "previewFrames": [q.start_frame + i for i in chosen],
        "previews": [preview(strip / 255, "grid")],
        "cache": {
            "id": key,
            "baseline": reason,
            "reusedFrames": count - len(received),
            "timestampHits": count - len(indices),
            "digestHits": len(matched),
            "capturedFrames": [i + q.start_frame for i in received],
            "reusedPairs": reused_pairs,
            "changedRanges": _ranges(dirty, q.start_frame) if reuse else None,
        },
        "scope": "Every frame at analysis resolution. Flow is in source pixels per frame. "
        "Tracks are composition coordinates starting at startFrame. Registration and contours "
        "are in analysis pixels. changedRanges compares premultiplied analysis pixels, not full resolution. "
        "Timestamp hits skip sampling; digest hits skip transport only. Optical flow uses luma. "
        "Findings are review candidates. Normal-speed playback is a separate check.",
    }
