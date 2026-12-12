"""Planar layer-space ↔ composition-space projection, including animated parent transforms."""

from __future__ import annotations

from typing import Annotated

import numpy as np
from pydantic import Field, model_validator

from .host import AtFrame, Id, native, state, verify
from .scene import scene


class Project(AtFrame):
    layer_path: Annotated[list[Id], Field(min_length=1, max_length=24)]
    points: Annotated[
        list[Annotated[list[float], Field(min_length=2, max_length=2)]], Field(max_length=256)
    ] = []
    inverse: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.inverse and not self.points:
            raise ValueError("inverse requires composition-space points")
        if len(set(self.layer_path)) != len(self.layer_path):
            raise ValueError("cyclic path")
        return self


def plane(matrix, three_d, width, height, camera=None, zoom=None, aspect=1.0):
    """Row-vector AE matrices. A 2D local point has z=0 and homogeneous weight 1."""
    world = np.asarray(matrix, dtype=float)
    if world.shape != (4, 4) or not np.isfinite(world).all():
        raise ValueError("invalid layer transform")
    if not three_d:
        return world[np.ix_([0, 1, 3], [0, 1, 3])]
    if not zoom or zoom <= 0:
        raise ValueError("missing_camera_zoom")
    if camera is None:
        camera = np.eye(4)
        camera[3, :3] = width / 2, height / 2, -zoom
    view = world @ np.linalg.inv(camera)
    perspective = np.array([[zoom / aspect, 0, 0], [0, zoom, 0], [width / 2, height / 2, 1], [0, 0, 0]])
    return view[[0, 1, 3]] @ perspective


def transform(h, points):
    if not len(points):
        return []
    coords = np.column_stack((np.asarray(points, dtype=float), np.ones(len(points)))) @ h
    return [
        (row[:2] / row[2]).tolist() if row[2] > 1e-8 and np.isfinite(row).all() else None
        for row in coords
    ]


def corners(rect):
    left, t, r, b = rect
    return [[left, t], [r, t], [r, b], [left, b]]


def bounds(points):
    if not points or None in points:
        return None
    a = np.array(points)
    return [*a.min(axis=0).tolist(), *a.max(axis=0).tolist()]


def matrices(ae, info):
    if not info["layers"]:
        return {}, []
    camera = info["camera"]
    ids = [layer["layerId"] for layer in info["layers"]]
    if camera:
        ids.append(camera["id"])
    out = native(ae, "layer_transforms", comp_id=info["compId"], layer_ids=ids, times=[info["time"]])
    raw = {x["layerId"]: x["matrix"] for x in out["transforms"]}
    cam = raw[camera["id"]] if camera else None
    zoom = camera["zoom"] if camera else out.get("defaultCameraZoom")
    warnings = set()
    if not zoom and any(layer["threeD"] for layer in info["layers"]):
        zoom = info["width"] * info["pixelAspect"] * 50 / 36
        warnings.add("estimated_default_camera")
    result = {}
    for layer in info["layers"]:
        if layer["collapse"]:
            warnings.add("collapsed_transformations")
        if abs(info["pixelAspect"] - 1) > 0.0001 or abs(layer["pixelAspect"] - 1) > 0.0001:
            warnings.add("non_square_pixels_verify_projection")
        result[layer["layerId"]] = plane(
            raw[layer["layerId"]],
            layer["threeD"],
            info["width"],
            info["height"],
            cam,
            zoom,
            info["pixelAspect"],
        )
    return result, sorted(warnings)


def project(ae, q: Project):
    before = state(ae, q.comp_id, q.frame)
    t = before["step"] * q.frame
    comp = q.comp_id
    chain, limitations = [], set()
    h = np.eye(3)
    for j, layer in enumerate(q.layer_path):
        info = scene(ae, comp, t, [layer])
        item = info["layers"][0]
        mats, warnings = matrices(ae, info)
        limitations.update(warnings)
        h = mats[layer] @ h
        if not item["visibleCandidate"]:
            limitations.add("not_currently_visible")
        chain.append(
            {
                "compId": comp,
                "layerId": layer,
                "name": item["name"],
                "time": t,
                "camera": info["camera"] if item["threeD"] else None,
            }
        )
        if j + 1 < len(q.layer_path):
            if item["sourceKind"] != "comp" or not item["sourceInRange"]:
                raise ValueError("invalid_nested_layer_path")
            if item["collapse"]:
                raise ValueError("collapsed_precomp_is_not_a_flat_plane")
            comp, t = item["sourceId"], item["sampleTime"]
    verify(ae, before)
    quad = transform(h, corners(item["rect"]))
    if None in quad:
        limitations.add("camera_near_plane")
    if q.inverse and abs(np.linalg.det(h)) < 1e-12:
        raise ValueError("non_invertible_layer_plane")
    result = transform(np.linalg.inv(h) if q.inverse else h, q.points)
    return {
        "ok": True,
        "compId": q.comp_id,
        "frame": q.frame,
        "chain": chain,
        "sourceRect": item["rect"],
        "projectedCorners": quad,
        "bounds": bounds(quad),
        "points": result,
        "space": "layer" if q.inverse else "composition",
        "layerToComp": h.tolist(),
        "limitations": sorted(limitations),
        "scope": "Planar geometry before pixel effects, masks, motion blur, clipping and occlusion.",
    }
