"""One scoped shot edit with before/after evidence. Never replay a write."""
from __future__ import annotations

from . import authoring, frame_review
from .checkpoints import protected_checkpoint
from .runtime import authorize, bridge, require_enabled


def _identity(state):
    return {k: state[k] for k in ("project", "revision", "compId", "activeId")}


def sample_frames(state, operations, frames):
    last = max(0, round(state["duration"]/state["step"])-1)
    if frames is not None:
        if (not isinstance(frames, list) or not 1 <= len(frames) <= 8 or
                not all(type(i) is int and 0 <= i <= last for i in frames) or
                frames != sorted(set(frames))):
            raise ValueError("use 1..8 increasing integer frames in the composition")
        return frames
    keys = {k["frame"] for op in operations if op["op"] == "curve" for k in op.get("keys", [])}
    keys.update(f for op in operations if op["op"] == "curve" for f in op.get("delete_frames", []))
    points = sorted(i for i in keys if 0 <= i <= last)
    if not points:
        points = [round(last*i/4) for i in range(5)]
    elif len(points) == 1:
        points += [max(0, points[0]-1), min(last, points[0]+1)]
    elif len(points) < 5:
        points += [round((a+b)/2) for a,b in zip(points,points[1:])]
    points = sorted(set(points))
    if len(points) > 8:
        points = [points[round((len(points)-1)*i/7)] for i in range(8)]
    return points


def _capture(ae, state, frames, roi):
    capture = frame_review.capture_frames(
        ae, times=[n*state["step"] for n in frames], comp_id=state["compId"],
        purpose="detail" if roi else "motion", roi=roi, state=state)
    return {"id": capture["captureId"], "grid": capture["grid"]["path"],
            "preview": capture["previewPlan"]}


def edit_shot(comp_id: int, operations: list[dict], *, dry_run=True, expected=None, frames=None,
              roi=None, save_current_aep=False, undo_name="AE2Claude Shot", confirm=False,
              watches=None, request_id=None):
    if type(comp_id) is not int or comp_id < 1:
        raise ValueError("explicit positive composition ID required")
    if not all(type(x) is bool for x in (dry_run, save_current_aep, confirm)):
        raise ValueError("expected boolean flags")
    if not isinstance(operations, list) or not operations or not all(isinstance(op,dict) for op in operations):
        raise ValueError("expected a nonempty operations array")
    if not dry_run:
        authorize(authoring.plan_risk(operations), confirm=confirm)
    require_enabled()
    from .receipts import once
    def run():
        with bridge() as ae:
            return _edit(ae, comp_id, operations, dry_run, expected, frames, roi, save_current_aep, undo_name, watches)
    return once(None if dry_run else request_id, "edit_shot",
                [comp_id, operations, expected, frames, roi, save_current_aep, undo_name, watches], run)


def _edit(ae, comp_id, operations, dry, expected, frames, roi, save, name, watches=None):
    report = {"ok": False, "outcome": "not_started", "dryRun": dry, "stage": "preflight"}
    try:
        state = frame_review.composition_state(ae, comp_id)
        identity = _identity(state)
        report["expected"] = {**identity, "time": state["time"]}
        if expected is not None and expected != identity and expected != report["expected"]:
            raise ValueError("revision_conflict")
        plan = authoring.apply(ae, comp_id, operations, True, identity, name, full_area=True)
        if not plan["ok"]:
            raise ValueError(plan["error"])
        normalized = authoring.validate_operations(operations)
        frames = sample_frames(state, normalized, frames)
        available = "render_frames" in ae.health.get("features", {}).get("nativeOperations", [])
        preview = frame_review.preview_plan(state["width"], state["height"], len(frames),
                                            purpose="detail" if roi else "motion", available=available, roi=roi)
        report.update(frames=frames, preview=preview, fullWorkArea=True, dirty=state["dirty"])
        if watches is not None:
            from . import impact
            report["impactPlan"] = impact.plan(ae, comp_id, watches)
        if not state["project"]:
            raise ValueError("save_project_before_edit")
        if state["dirty"] and not save:
            raise ValueError("unsaved_edits_require_explicit_save")
        if dry:
            return {**report, "ok": True, "outcome": "plan"}
        require_enabled()
        report["stage"] = "checkpoint"
        backup = protected_checkpoint(ae, name, expected=identity, save_current_aep=save)
        report["checkpoint"] = backup
        identity = {**identity, "revision": backup["revision"]}
        state = frame_review.composition_state(ae, comp_id)
        if state["dirty"] or _identity(state) != identity:
            raise RuntimeError("project_changed_after_checkpoint")
        report["stage"] = "before"
        report["before"] = _capture(ae, state, frames, roi)
        if watches is not None:
            report["impactBefore"] = impact.capture(ae, comp_id, watches)
        require_enabled()
        if frame_review.composition_state(ae, comp_id) != state:
            raise RuntimeError("context_changed_before_apply")
        report.update(stage="apply", outcome="unknown", retrySafe=False)
        result = authoring.apply(ae, comp_id, operations, False,
                                 {**identity, "time": state["time"]}, name, full_area=True)
        report.update(edit=result, outcome=result["outcome"])
        if not result["ok"]:
            return {**report, "error": result["error"]}
        report.update(stage="readback", outcome="applied_unverified")
        after = frame_review.composition_state(ae, comp_id)
        if (_identity(after) != result["state"] or after["project"] != state["project"] or
                after["activeId"] != state["activeId"] or after["step"] != state["step"] or
                abs(after["time"]-state["time"]) > 1e-6):
            raise RuntimeError("view_or_project_changed")
        start, duration = after["workArea"]
        if abs(start) > 1e-6 or abs(duration-after["duration"]) > 1e-6:
            raise RuntimeError("work_area_readback_failed")
        report["workArea"] = after["workArea"]
        report["stage"] = "after"
        report["after"] = _capture(ae, after, frames, roi)
        if frame_review.composition_state(ae, comp_id) != after:
            raise RuntimeError("project_changed_during_review")
        report["stage"] = "compare"
        report["comparisons"] = []
        for index, frame in enumerate(frames):
            require_enabled()
            diff = frame_review.compare_frames(report["before"]["id"], index, report["after"]["id"], index)
            report["comparisons"].append(dict(frame=frame, changedPixels=diff["changedPixels"],
                changedRatio=diff["changedRatio"], bbox=diff["bbox"], maxAbsDiff=diff["maxAbsDiff"],
                diff=diff["diff"]["path"], sideBySide=diff["sideBySide"]["path"]))
        report.update(ok=True, stage="complete", outcome="applied",
                      visibleChange=any(x["changedPixels"] for x in report["comparisons"]),
                      visualApproval="pending", metric="8-bit sampled preview pixels, threshold 8")
        if watches is not None:
            report.update(ok=False, stage="impact", outcome="applied_unverified")
            report["impactReview"] = impact.compare(ae, report["impactBefore"]["baseline"])
            if frame_review.composition_state(ae, comp_id) != after:
                raise RuntimeError("project_changed_during_review")
            if report["impactReview"]["ok"]:
                report.update(ok=True, stage="complete", outcome="applied")
            else:
                report.update(outcome="applied_review_failed", error="check_impact_report", retrySafe=False)
        from .review import attach
        attach("edit_shot", report)
    except Exception as exc:
        report["error"] = str(exc)
    return report
