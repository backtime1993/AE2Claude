"""Strict common host inputs. Queries use stable IDs without changing AE selection or time."""

from __future__ import annotations

import json
import math
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from ..runtime import require_enabled

Id = Annotated[int, Field(gt=0, le=2147483647)]
Frame = Annotated[int, Field(ge=0, le=2147483647)]
Region = Annotated[list[Annotated[int, Field(ge=0, le=30000)]], Field(min_length=4, max_length=4)]


class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Target(Request):
    comp_id: Id


class AtFrame(Target):
    frame: Frame


def jsx(ae, body, **kwargs):
    require_enabled()
    data = json.dumps(kwargs, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    script = (
        "(function(q){var p=app.project;try{"
        + body
        + "}catch(e){return JSON.stringify({ok:false,error:String(e),line:e.line});}})("
        + data
        + ")"
    )
    result = json.loads(ae.run_jsx(script, timeout=120000))
    if not result.get("ok"):
        raise ValueError(result.get("error", "host_query_failed"))
    return result


def check_region(roi, width=None, height=None):
    if roi is None:
        return
    left, t, r, b = roi
    if not (left < r and t < b) or (width is not None and (r > width or b > height)):
        raise ValueError("invalid or out-of-bounds region [left,top,right,bottom)")


def state(ae, comp_id, *frames):
    from ..frame_review import composition_state

    require_enabled()
    s = composition_state(ae, comp_id)
    if s["compId"] != comp_id or s["step"] <= 0 or s["duration"] <= 0:
        raise ValueError("invalid_target_composition")
    limit = math.ceil(s["duration"] / s["step"] - 1e-6)
    if any(f < 0 or f >= limit for f in frames):
        raise ValueError(f"frame outside composition: 0..{limit - 1}")
    return s


def verify(ae, before):
    after = state(ae, before["compId"])
    if before.get("rootId") != after.get("rootId"):
        raise RuntimeError("project_changed_during_inspection")
    for key in ("project", "revision", "compId", "step", "duration", "width", "height"):
        if after[key] != before[key]:
            raise RuntimeError("project_changed_during_inspection")


def native(ae, operation, **kwargs):
    require_enabled()
    available = ae.health.get("features", {}).get("nativeOperations", [])
    if operation not in available:
        raise RuntimeError(
            "loaded AE bridge lacks " + operation + ", install the matching AE2Claude plugin"
        )
    result = ae._native_request(operation, kwargs)
    if not result.get("ok"):
        raise RuntimeError(result.get("error", operation + " failed"))
    return result


COMP = """
var c=p.itemByID(q.comp);
if(!(c instanceof CompItem))throw Error('missing_comp');
"""
