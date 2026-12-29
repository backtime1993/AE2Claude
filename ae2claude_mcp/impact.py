"""Project-scoped full-frame witnesses for cross-composition and regional review."""
from __future__ import annotations

import json
import re
import uuid
from typing import Annotated, Literal

import numpy as np
from PIL import Image
from pydantic import Field

from .inspection import graph
from .inspection.host import Frame, Id, Region, Request, check_region, native, state, verify
from .inspection.pixels import unpack
from .previews import preview_root, prune_if_due


class Watch(Request):
    comp_id: Id
    frames: Annotated[list[Frame], Field(min_length=1, max_length=16)]
    expect: Literal["change", "unchanged", "observe"]
    regions: Annotated[list[Region], Field(max_length=16)] = []


def plan(ae, root, watches):
    if not isinstance(watches, list) or not 1 <= len(watches) <= 12:
        raise ValueError("choose 1..12 watched compositions")
    selected = [Watch.model_validate(w) for w in watches]
    ids = {w.comp_id for w in selected}
    if len(ids) != len(selected) or sum(len(w.frames) for w in selected) > 32:
        raise ValueError("one entry per composition and at most 32 sample frames")
    before = state(ae, root)
    graph_result = graph.dependencies(ae, graph.Graph(item_id=root, direction="downstream"))
    total = 0
    targets = []
    for watch in selected:
        if watch.frames != sorted(set(watch.frames)):
            raise ValueError("frames must be unique and increasing")
        if watch.regions and watch.expect == "unchanged":
            raise ValueError("an unchanged composition cannot have allowed edit regions")
        s = state(ae, watch.comp_id, *watch.frames)
        if (s["project"], s["revision"]) != (before["project"], before["revision"]):
            raise RuntimeError("project_changed_during_inspection")
        size = s["width"]*s["height"]*4
        total += size*len(watch.frames)
        if size > 32 << 20 or total > 256 << 20:
            raise ValueError("impact review exceeds the full-frame budget, split the review")
        for region in watch.regions:
            check_region(region, s["width"], s["height"])
        targets.append({**watch.model_dump(), "format":[s[k] for k in ("width","height","step","duration")]})
    verify(ae, before)
    return {"root":root, "project":before["project"], "rootId":before.get("rootId"), "revision":before["revision"],
            "session":ae.health["sessionId"], "targets":targets,
            "potential":graph_result["compositions"], "coverage":graph_result["coverage"],
            "unwatched":sorted(set(graph_result["compositions"])-ids)}


def _pixels(ae, watch, frame):
    width, height, step, _ = watch["format"]
    t = frame * step
    data = native(ae, "render_frames", comp_id=watch["comp_id"], times=[t], downsample=1)
    row, = data["frames"]
    if (data["compId"] != watch["comp_id"] or (row["width"],row["height"]) != (width,height)
            or not abs(row["time"]-t) <= 1e-6):
        raise RuntimeError("unexpected impact frame geometry or time")
    size = width * height * 4
    raw = row["rgba"] if "rgba" in row else unpack(row["rgbaZlib"], size)
    if len(raw) != size:
        raise RuntimeError("incomplete impact frame")
    return np.frombuffer(raw, np.uint8).reshape(height,width,4)


def delta(a, b):
    """Visible differences over black and white, including alpha and ignoring hidden RGB."""
    if a.shape != b.shape or a.ndim != 3 or a.shape[-1] != 4:
        raise ValueError("impact frame shape mismatch")
    out = np.zeros(a.shape[:2], np.uint8)
    for y in range(0, len(a), 128):
        x1, x2 = (im[y:y+128].astype(np.int32) for im in (a,b))
        da = x1[...,3:4] - x2[...,3:4]
        black = ((x1[...,:3]*x1[...,3:4]+127)//255 - (x2[...,:3]*x2[...,3:4]+127)//255)
        out[y:y+128] = np.maximum(np.abs(da[...,0]), np.maximum(np.abs(black),np.abs(black-da)).max(2))
    return out


def judge(before, noise, after, repeat, watch, threshold):
    diff = delta(before, after)
    unstable = np.maximum(noise, delta(after, repeat)) > threshold
    allowed = np.full(diff.shape, not watch["regions"] and watch["expect"]!="unchanged", bool)
    for x,y,right,bottom in watch["regions"]:
        allowed[y:bottom,x:right] = True
    changed = (diff > threshold) & ~unstable
    outside = changed & ~allowed
    overlay = np.zeros((*diff.shape,3), np.uint8)
    overlay[changed] = [48,190,118]
    overlay[outside] = [255,38,96]
    overlay[unstable] = [255,187,0]
    return {"inside":int((changed & allowed).sum()), "outside":int(outside.sum()),
            "unstable":int(unstable.sum()),"peak":int(diff.max())}, overlay


def _paths(key):
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("invalid baseline identifier")
    return preview_root()/f"impact56-{key}.json"


def _files(key, i):
    return [preview_root()/f"impact56-{key}-{i}-{suffix}.png" for suffix in ("base","noise")]


def capture(ae, root, watches, threshold=3):
    if type(threshold) is not int or not 0 <= threshold <= 255:
        raise ValueError("threshold must be 0..255")
    prune_if_due()
    report = plan(ae, root, watches)
    key = uuid.uuid4().hex
    before = state(ae, root)
    if not report["session"] or any(before.get(k) != report[k] for k in ("project","revision","rootId")):
        raise RuntimeError("unstable source identity")
    index = 0
    for watch in report["targets"]:
        for frame in watch["frames"]:
            first = _pixels(ae, watch, frame)
            jitter = delta(first, _pixels(ae, watch, frame))
            for path, pixels in zip(_files(key,index), (first,jitter)):
                Image.fromarray(pixels).save(path, compress_level=1)
            index += 1
    verify(ae, before)
    result = {**report, "ok":True, "baseline":key, "threshold":threshold}
    _paths(key).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def compare(ae, key):
    ref = json.loads(_paths(key).read_text(encoding="utf-8"))
    if ref["session"] != ae.health.get("sessionId"):
        raise ValueError("baseline belongs to another AE session")
    start = state(ae, ref["root"])
    if start["project"] != ref["project"] or start.get("rootId") != ref["rootId"]:
        raise ValueError("baseline belongs to another project")
    watches = [{k:w[k] for k in ("comp_id","frames","expect","regions")} for w in ref["targets"]]
    current = plan(ae, ref["root"], watches)
    if current["targets"] != ref["targets"]:
        raise ValueError("composition geometry or timing changed")
    results, index = [], 0
    for watch in ref["targets"]:
        rows = []
        for frame in watch["frames"]:
            with Image.open(_files(key,index)[0]) as img, Image.open(_files(key,index)[1]) as jitter:
                if img.size != tuple(watch["format"][:2]) or jitter.size != img.size or (img.mode,jitter.mode)!=("RGBA","L"):
                    raise ValueError("invalid impact baseline")
                metrics, overlay = judge(np.asarray(img),np.asarray(jitter),_pixels(ae,watch,frame),
                                         _pixels(ae,watch,frame),watch,ref["threshold"])
            diff = preview_root()/f"diff-{uuid.uuid4().hex}.png"
            Image.fromarray(overlay).save(diff, compress_level=1)
            rows.append({"frame":frame, **metrics, "diff":str(diff)})
            index += 1
        changed = any(r["inside"] for r in rows)
        missing = watch["expect"] == "change" and not changed
        status = ("violation" if any(r["outside"] for r in rows) else
                  "inconclusive" if any(r["unstable"] for r in rows) else
                  "expected_change_missing" if missing else "pass")
        results.append({"compId":watch["comp_id"],"expect":watch["expect"],"status":status,"frames":rows})
    verify(ae, start)
    return {"ok":all(r["status"]=="pass" for r in results), "baseline":key, "results":results,
            "unwatched":sorted(set(ref["unwatched"]+current["unwatched"])),
            "beforeCoverage":ref["coverage"], "afterCoverage":current["coverage"],
            "scope":"Watched frames only, 8-bit working-space RGBA. Green allowed, pink unexpected, amber unstable. Cached renders can hide noise."}
