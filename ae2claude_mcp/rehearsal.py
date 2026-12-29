"""Rehearse a typed edit in an explicitly selected second AE. Never promote a result."""
from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path

from . import authoring, local_pipe, receipts
from .agent_runtime import target_bridge
from .inspection.host import jsx, state
from .previews import preview_root
from .runtime import authorize, require_enabled


_INSPECT = """
return JSON.stringify({ok:true,version:app.version,build:app.buildNumber,root:p.rootFolder.id,
    revision:p.revision,file:p.file?p.file.fsName:"unsaved",items:p.numItems,
    dirty:typeof p.dirty==="boolean"?p.dirty:null,active:p.activeItem?p.activeItem.id:0});
"""

_OPEN = """
if(p.file||p.numItems!==0||p.dirty!==false||p.revision!==q.rev||p.rootFolder.id!==q.root)
    throw Error("peer_no_longer_empty");
var f=new File(q.path);
if(!f.exists||!app.open(f))throw Error("cannot_open_rehearsal");
p=app.project;
""" + _INSPECT


def _snapshot(ae):
    return jsx(ae, _INSPECT)


def _identity(s):
    return {k:s[k] for k in ("project","compId","revision","activeId","time")}


def _pair(src, dst, source, blank):
    ids = [host.health.get("pid") for host in (src, dst)]
    if not all(type(i) is int and i > 0 for i in ids) or ids[0] == ids[1]:
        raise ValueError("two distinct AE processes required")
    if source["sessionId"] == blank["sessionId"]:
        raise ValueError("two distinct AE sessions required")
    for host, target in ((src,source),(dst,blank)):
        if not host.health.get("features",{}).get("sessionGuard") or host.health["sessionId"] != target["sessionId"]:
            raise ValueError("session guard required")
    left, right = _snapshot(src), _snapshot(dst)
    if left["file"] != source["file"] or right["file"] != blank["file"]:
        raise ValueError("project changed since discovery")
    if not left["version"] or (left["version"],left.get("build")) != (right["version"],right.get("build")):
        raise ValueError("choose the same AE version and build")
    if right["file"] != "unsaved" or right["items"] or right["dirty"] is not False:
        raise ValueError("peer must be empty and clean")
    if type(left["dirty"]) is not bool:
        raise ValueError("cannot determine source dirty state")
    return left, right


def _copy(ae, src, path, native):
    if native:
        name = "" if src["file"] == "unsaved" else src["file"]
        identity = "|".join(map(str, [src["revision"],src["root"],src["active"],int(src["dirty"]),name]))
        payload = (identity+"\0"+str(path)).encode("utf-8")
        answer = local_pipe.exchange(*ae._pipe, 3, payload, timeout_ms=120000)
        if not answer.get("ok") or not answer.get("sourceUnchanged"):
            raise RuntimeError(answer.get("error","native_copy_unverified"))
    else:
        origin = Path(src["file"])
        stamp = origin.stat()
        with origin.open("rb") as reader, path.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
        current = origin.stat()
        if ((stamp.st_mtime_ns, stamp.st_size) != (current.st_mtime_ns, current.st_size)
                or path.stat().st_size != stamp.st_size):
            raise RuntimeError("file changed while copying")
    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError("empty rehearsal copy")


def rehearse(source, blank, comp_id, operations, *, dry_run=True, expected=None, request_id=None,
             confirm=False, watches=None):
    require_enabled()
    if type(comp_id) is not int or comp_id < 1 or type(dry_run) is not bool:
        raise ValueError("explicit composition ID and boolean dry_run required")
    authoring.validate_operations(operations)
    if not dry_run:
        if confirm is not True or not expected or not request_id:
            raise ValueError("pass expected from dry run, unique request_id and confirm=true")
        authorize(authoring.plan_risk(operations), confirm=confirm)
    payload = [source,blank,comp_id,operations,watches]
    digest = hashlib.sha256(json.dumps(payload,sort_keys=True,allow_nan=False).encode()).hexdigest()
    def run():
        with target_bridge(source) as src, target_bridge(blank) as dst:
            left, right = _pair(src,dst,source,blank)
            initial = state(src,comp_id)
            if (initial["project"] or "unsaved",initial["revision"],initial["dirty"]) != (
                    left["file"],left["revision"],left["dirty"]):
                raise ValueError("source changed during preflight")
            token = {"source":left,"peer":right,"comp":_identity(initial),"digest":digest}
            if not dry_run and expected != token:
                raise ValueError("rehearsal preflight expired")
            native = left["dirty"] or left["file"] == "unsaved" or Path(left["file"]).suffix.lower() != ".aep"
            if native and not getattr(src,"_pipe",None):
                raise ValueError("this source needs the native copy operation, no save fallback")
            name = "AE2Claude Rehearsal"
            plan = authoring.apply(src,comp_id,operations,True,token["comp"],name)
            if not plan["ok"]:
                return plan
            report = {"ok":True,"dryRun":dry_run,"expected":token,"copyMode":"native" if native else "file"}
            if watches is not None:
                from . import impact
                report["impactPlan"] = impact.plan(src,comp_id,watches)
            if dry_run:
                return report
            if _pair(src,dst,source,blank) != (left,right) or state(src,comp_id) != initial:
                raise ValueError("source or peer changed during preflight")
            path = preview_root().resolve()/"AE2Claude-Rehearsals"/uuid.uuid4().hex/"rehearsal.aep"
            path.parent.mkdir(parents=True, exist_ok=False)
            report.update(ok=False,copyPath=str(path),retrySafe=False)
            def mark(stage):
                require_enabled()
                report["stage"] = stage
                receipts.stage(request_id, stage, copyPath=str(path))
            try:
                mark("copying")
                _copy(src,left,path,native)
                if _snapshot(src) != left or state(src,comp_id) != initial:
                    raise RuntimeError("source_changed_after_copy")
                mark("opening")
                opened = jsx(dst,_OPEN,rev=right["revision"],root=right["root"],path=str(path))
                if (opened["dirty"] is not False or not path.samefile(opened["file"])
                        or opened["items"] != left["items"]):
                    raise RuntimeError("unverified_rehearsal_project")
                peer = state(dst,comp_id)
                if (peer["project"] != opened["file"] or peer["revision"] != opened["revision"]
                        or peer["dirty"] or any(peer[k]!=initial[k] for k in ("step","duration","width","height"))):
                    raise RuntimeError("unexpected_rehearsal_comp")
                guard = _identity(peer)
                pre = authoring.apply(dst,comp_id,operations,True,guard,name)
                if not pre["ok"]:
                    raise ValueError(pre["error"])
                if watches is not None:
                    report["before"] = impact.capture(dst,comp_id,watches)
                mark("editing")
                result = authoring.apply(dst,comp_id,operations,False,guard,name)
                report["edit"] = result
                if result["ok"] and watches is not None:
                    mark("reviewing")
                    report["impactReview"] = impact.compare(dst,report["before"]["baseline"])
                report["sourceUnchanged"] = _snapshot(src)==left and state(src,comp_id)==initial
                report["ok"] = (result["ok"] and report["sourceUnchanged"]
                                and report.get("impactReview",{}).get("ok",True))
                report["stage"] = "complete"
            except Exception as exc:
                report["error"] = str(exc)
            return report
    return receipts.once(None if dry_run else request_id,"rehearsal",[payload,expected],run)
