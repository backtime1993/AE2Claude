"""Content-addressed local edit receipts and conflict-checked property restoration.

Only typed numeric properties are reversible. Scripts and expression bodies are never
persisted or replayed. Capture in the same host dispatch as a plan prevents races.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Annotated

from pydantic import Field, model_validator

from .inspection.host import Id, Request, Target
from .runtime import authorize, require_enabled

Receipt = Annotated[str, Field(pattern="^[0-9a-f]{32}$")]
_MAX_RECORD = 1500000


class History(Request):
    receipt_id: Receipt | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    comp_id: Annotated[int, Field(gt=0)] | None = None


class WatchTarget(Request):
    layer: Id
    path: Annotated[
        list[
            Annotated[str, Field(min_length=1, max_length=255)]
            | Annotated[int, Field(ge=0, le=2147483646)]
        ],
        Field(min_length=1, max_length=64),
    ]


class Watch(Target):
    targets: Annotated[list[WatchTarget], Field(min_length=1, max_length=64)] | None = None
    baseline: Receipt | None = None
    name: Annotated[str, Field(min_length=1, max_length=100)] = "Selected properties"

    @model_validator(mode="after")
    def check_selection(self):
        if bool(self.targets) == bool(self.baseline):
            raise ValueError("provide targets for a baseline, or a baseline ID to compare")
        if self.targets and len({(t.layer, tuple(t.path)) for t in self.targets}) != len(self.targets):
            raise ValueError("duplicate property target")
        return self


class Restore(Request):
    receipt_id: Receipt
    indices: Annotated[list[Annotated[int, Field(ge=0, le=255)]], Field(min_length=1, max_length=64)]
    dry_run: bool = True
    expected: dict | None = None
    confirm: bool = False

    @model_validator(mode="after")
    def guard(self):
        if len(self.indices) != len(set(self.indices)):
            raise ValueError("duplicate property index")
        if not self.dry_run and (not self.confirm or not self.expected):
            raise ValueError("restore requires a fresh preflight expected and confirm=true")
        return self


def root():
    return Path(os.environ.get("AE2CLAUDE_HISTORY_ROOT", Path.home() / ".ae2claude" / "history"))


def _encode(record):
    return json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")


def _id(data):
    return hashlib.sha256(data).hexdigest()[:32]


def _store(record, *, baseline=False):
    data = _encode(record)
    if len(data) > _MAX_RECORD:
        raise ValueError("history_budget_exceeded")
    receipt = _id(data)
    folder = root() / "baselines" if baseline else root()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (receipt + ".json")
    with path.open("xb") as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())
    return receipt


def _read(receipt, *, baseline=False):
    if not re.fullmatch("[0-9a-f]{32}", receipt):
        raise ValueError("invalid receipt")
    folder = root() / "baselines" if baseline else root()
    path = folder / (receipt + ".json")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > _MAX_RECORD:
        raise ValueError("missing or oversized receipt")
    data = path.read_bytes()
    if _id(data) != receipt:
        raise ValueError("history_integrity_failed")
    record = json.loads(data)
    if record.get("format") != ("ae2claude-baseline/1" if baseline else "ae2claude-edit/1"):
        raise ValueError("unknown history format")
    return record


def _summary(receipt, record):
    return {
        "id": receipt,
        "timeNs": record["timeNs"],
        "name": record["name"],
        "compId": record["compId"],
        "project": record["project"],
        "outcome": record["outcome"],
        "operations": record["operations"],
        "reversible": [r["index"] for r in record["entries"] if r["restorable"]],
        "entries": len(record["entries"]),
        "untracked": record["untracked"],
    }


def history(q: History):
    require_enabled()
    if q.receipt_id:
        record = _read(q.receipt_id)
        if q.comp_id and record["compId"] != q.comp_id:
            raise ValueError("receipt does not match composition")
        return {"ok": True, "id": q.receipt_id, **record}
    files = sorted(root().glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    rows, invalid = [], 0
    for f in files:
        try:
            record = _read(f.stem)
            if q.comp_id is None or record["compId"] == q.comp_id:
                rows.append(_summary(f.stem, record))
        except (OSError, ValueError, KeyError, TypeError):
            invalid += 1
        if len(rows) >= q.limit:
            break
    return {"ok": True, "receipts": rows, "unreadable": invalid}


def targets(ops):
    seen = set()
    paths, skipped = [], []
    for index, op in enumerate(ops):
        kind = op["op"]
        if (
            type(op.get("layer")) is not int
            or kind not in {"set", "curve", "center_anchor"}
            or op.get("separate") is not None
            or op.get("axis") is not None
        ):
            skipped.append(index)
            continue
        props = (
            [["ADBE Transform Group", "ADBE Anchor Point"], ["ADBE Transform Group", "ADBE Position"]]
            if kind == "center_anchor"
            else [op["path"]]
        )
        for path in props:
            key = (op["layer"], tuple(path))
            if key in seen:
                continue
            if len(paths) >= 64:
                skipped.append(index)
                break
            seen.add(key)
            paths.append({"layer": op["layer"], "path": path})
    return paths, skipped


# Numeric values and keys are sampled before and after the write, in the same undo scope.
CAPTURE = r"""
function historyKind(t){
    if(t===KeyframeInterpolationType.LINEAR)return "LINEAR";
    if(t===KeyframeInterpolationType.BEZIER)return "BEZIER";
    if(t===KeyframeInterpolationType.HOLD)return "HOLD";
    throw Error("interpolation_unsupported");
}
function historyEase(a){
    var result=[];for(var i=0;i<a.length;i++)result.push([a[i].speed,a[i].influence]);return result;
}
function historyTarget(d){
    var l=resolveLayer(d.layer),v=l,signature=[];
    for(var j=0;j<d.path.length;j++){
        v=property(v,[d.path[j]]);
        signature.push([v.matchName,v.name,v.propertyIndex]);
    }
    return {l:l,p:v,signature:signature};
}
function historySample(d,budget){
    var row={target:d};
    try{
        var a=historyTarget(d),v=a.p;
        row.signature=a.signature;row.layerName=a.l.name;row.source=a.l.source?a.l.source.id:null;
        if(v.propertyType!==PropertyType.PROPERTY)throw Error('not_a_property');
        if(v.canSetExpression&&v.expression)throw Error('expression_present');
        if(v.isSeparationLeader&&v.dimensionsSeparated)throw Error('dimensions_separated');
        var kind=v.propertyValueType;
        if(kind!==PropertyValueType.OneD && kind!==PropertyValueType.TwoD && kind!==PropertyValueType.ThreeD &&
           kind!==PropertyValueType.TwoD_SPATIAL && kind!==PropertyValueType.ThreeD_SPATIAL && kind!==PropertyValueType.COLOR)
            throw Error('unsupported_value_type');
        if(v.numKeys>budget.left)throw Error('journal_key_budget');
        budget.left-=v.numKeys;
        row.kind=String(kind);row.spatial=!!v.isSpatial;
        row.value=v.numKeys?null:v.value;row.keys=[];
        for(var i=1;i<=v.numKeys;i++){
            var pos=v.keyTime(i)/c.frameDuration, frame=Math.round(pos);
            if(Math.abs(pos-frame)>.0001)throw Error('off_grid_keys');
            var key={frame:frame,value:v.keyValue(i),incoming:historyKind(v.keyInInterpolationType(i)),
                outgoing:historyKind(v.keyOutInterpolationType(i)),teIn:historyEase(v.keyInTemporalEase(i)),
                teOut:historyEase(v.keyOutTemporalEase(i)),auto:v.keyTemporalAutoBezier(i),
                continuous:v.keyTemporalContinuous(i)};
            if(typeof v.keyLabel==='function')key.label=v.keyLabel(i);
            if(row.spatial){
                if(v.keyRoving(i))throw Error('roving_key');
                key.stIn=v.keyInSpatialTangent(i);key.stOut=v.keyOutSpatialTangent(i);
                key.spatialAuto=v.keySpatialAutoBezier(i);key.spatialContinuous=v.keySpatialContinuous(i);
            }
            row.keys.push(key);
        }
    }catch(e){row.reason=String(e);delete row.value;delete row.keys;}
    return row;
}
function historyRead(targets){
    var rows=[],budget={left:768};
    for(var k=0;k<targets.length;k++)rows.push(historySample(targets[k],budget));
    return rows;
}
function historySame(a,b){
    if(a===b)return true;
    if(typeof a!==typeof b||a==null||b==null)return false;
    if(typeof a==='number')return isFinite(a)&&isFinite(b)&&Math.abs(a-b)<=1e-7*Math.max(1,Math.abs(a),Math.abs(b));
    if(typeof a!=='object'||(a instanceof Array)!==(b instanceof Array))return false;
    if(a instanceof Array){
        if(a.length!==b.length)return false;
        for(var j=0;j<a.length;j++)if(!historySame(a[j],b[j]))return false;
        return true;
    }
    var k;
    for(k in a)if(a.hasOwnProperty(k)&&(!b.hasOwnProperty(k)||!historySame(a[k],b[k])))return false;
    for(k in b)if(b.hasOwnProperty(k)&&!a.hasOwnProperty(k))return false;
    return true;
}
"""

_RESTORE = (
    CAPTURE
    + r"""
var ident=identity();
if(!ident.project || ident.project!==q.project || c.name!==q.compName || Math.abs(c.frameDuration-q.step)>1e-9)
    return JSON.stringify({ok:false,error:'different_project_or_comp',outcome:'not_started'});
if(q.expected&&!historySame(q.expected,ident))
    return JSON.stringify({ok:false,error:'revision_conflict',outcome:'not_started'});
var targets=[],i,refs={},conflicts=[],tracks={};
for(i=0;i<q.entries.length;i++)targets.push(q.entries[i].after.target);
var prior=historyRead(targets);
for(i=0;i<q.entries.length;i++){
    var row=q.entries[i],target=row.after.target;
    if(!historySame(prior[i],row.after)||row.before.reason||row.after.reason||
       !historySame(row.before.signature,row.after.signature)||!historySame(row.before.target,target)||
       historyTarget(target).l.locked)conflicts.push(row.index);
    var key=JSON.stringify([target.layer,row.after.signature]);
    if(tracks[key])conflicts.push(row.index);tracks[key]=true;
}
if(conflicts.length)return JSON.stringify({ok:false,error:'property_conflict',conflicts:conflicts,outcome:'not_started'});
if(q.dry)return JSON.stringify({ok:true,dryRun:true,state:ident,outcome:'plan',count:q.entries.length});
function ease(a){
    var out=[];for(var k=0;k<a.length;k++)out.push(new KeyframeEase(a[k][0],a[k][1]));return out;
}
function put(d){
    var v=historyTarget(d.target).p;
    for(var k=v.numKeys;k>0;k--)v.removeKey(k);
    if(!d.keys.length){v.setValue(d.value);return;}
    var a,i;
    for(i=0;i<d.keys.length;i++){
        a=d.keys[i];v.setValueAtTime(a.frame*c.frameDuration,a.value);
    }
    for(i=1;i<=d.keys.length;i++){
        a=d.keys[i-1];
        var inType=KeyframeInterpolationType[a.incoming],outType=KeyframeInterpolationType[a.outgoing];
        v.setInterpolationTypeAtKey(i,inType,outType);
        if(a.incoming==="BEZIER"||a.outgoing==="BEZIER"){
            v.setTemporalEaseAtKey(i,ease(a.teIn),ease(a.teOut));
            v.setInterpolationTypeAtKey(i,inType,outType);
            if(a.incoming==="BEZIER"&&a.outgoing==="BEZIER"){
                v.setTemporalContinuousAtKey(i,a.continuous);
                v.setTemporalAutoBezierAtKey(i,a.auto);
            }
        }
        if(d.spatial){
            v.setSpatialTangentsAtKey(i,a.stIn,a.stOut);
            v.setSpatialContinuousAtKey(i,a.spatialContinuous);
            v.setSpatialAutoBezierAtKey(i,a.spatialAuto);
        }
        if(a.label!=null&&typeof v.setLabelAtKey==='function')v.setLabelAtKey(i,a.label);
    }
}
var err=null,done=0,attempted=0,recovered=false;
app.beginUndoGroup("AE2Claude restore properties");
try{
    for(i=0;i<q.entries.length;i++){attempted=i+1;put(q.entries[i].before);done++;}
    var readback=historyRead(targets);
    for(i=0;i<readback.length;i++){
        if(!historySame(readback[i],q.entries[i].before))throw Error("restore_readback_failed:"+q.entries[i].index);
    }
}catch(e){
    err=String(e);
    // Put back only the properties already attempted in this same dispatch.
    for(i=attempted-1;i>=0;i--){try{put(prior[i]);}catch(ignored){}}
    recovered=historySame(historyRead(targets),prior);
}finally{app.endUndoGroup();}
return JSON.stringify({ok:err===null,outcome:err?(recovered?'rolled_back':'partial'):'applied',
    error:err,completed:recovered?0:done,rollbackVerified:recovered,
    state:identity(),singleUndoGroup:true,retrySafe:false,beforeRows:prior,afterRows:historyRead(targets),
    compName:c.name,step:c.frameDuration});
"""
)


def record(result, name, ops, untracked, *, restored_from=None):
    """Never convert a journal IO failure into an invitation to replay an AE write."""
    before = result.pop("beforeRows", [])
    after = result.pop("afterRows", [])
    if result.get("outcome") not in ("applied", "partial", "observed") or not result.get("state"):
        return result
    try:
        identity = result["state"]
        saved = bool(identity.get("project"))
        entries = []
        for idx, (a, b) in enumerate(zip(before, after, strict=True)):
            reason = a.get("reason") or b.get("reason")
            if not reason and not saved:
                reason = "unsaved_project"
            if not reason and a == b:
                reason = "unchanged"
            if not reason and any(
                a.get(k) != b.get(k)
                for k in ("target", "signature", "layerName", "source", "kind", "spatial")
            ):
                reason = "target_identity_changed"
            if result.get("outcome") == "partial":
                reason = "partial_edit"
            entries.append(
                {"index": idx, "restorable": not reason, "reason": reason, "before": a, "after": b}
            )
        rec = {
            "format": "ae2claude-edit/1",
            "name": name,
            "timeNs": time.time_ns(),
            "project": identity.get("project"),
            "compId": identity["compId"],
            "revision": identity.get("revision"),
            "compName": result.get("compName"),
            "step": result.get("step"),
            "operations": [op["op"] for op in ops],
            "entries": entries,
            "outcome": result["outcome"],
            "untracked": untracked,
            "restoredFrom": restored_from,
        }
        key = _store(rec)
        result["history"] = _summary(key, rec)
    except Exception as exc:
        result["history"] = {"recorded": False, "error": str(exc), "retrySafe": False}
    return result


def watch(ae, q: Watch):
    """Compare manual, native or external edits between two explicit reads. Never poll or hook AE."""
    from .authoring import _host

    require_enabled()
    baseline = _read(q.baseline, baseline=True) if q.baseline else None
    if baseline and baseline["state"]["compId"] != q.comp_id:
        raise ValueError("baseline does not match composition")
    subjects = (
        [row["target"] for row in baseline["rows"]] if baseline else [t.model_dump() for t in q.targets]
    )
    if len(json.dumps(subjects, ensure_ascii=True)) > 256000:
        raise ValueError("property selection exceeds budget")
    snapshot = _host(
        ae,
        q.comp_id,
        dict(targets=subjects),
        CAPTURE
        + r"""
    var id=identity();
    if(!id.project)throw Error("save_project_before_baseline");
    return JSON.stringify({ok:true,state:id,compName:c.name,step:c.frameDuration,rows:historyRead(q.targets)});
    """,
    )
    if not snapshot.get("ok"):
        return snapshot
    if baseline is None:
        if not any(not row.get("reason") for row in snapshot["rows"]):
            raise ValueError("no supported numeric properties")
        key = _store(
            {**snapshot, "format": "ae2claude-baseline/1", "name": q.name, "timeNs": time.time_ns()},
            baseline=True,
        )
        return {
            "ok": True,
            "compId": q.comp_id,
            "baseline": key,
            "outcome": "captured",
            "properties": [
                {"index": i, "target": r["target"], "reason": r.get("reason")}
                for i, r in enumerate(snapshot["rows"])
            ],
        }
    if (
        baseline["state"]["project"] != snapshot["state"]["project"]
        or baseline["compName"] != snapshot["compName"]
        or abs(baseline["step"] - snapshot["step"]) > 1e-9
    ):
        raise ValueError("different_project_or_comp")
    snapshot.update(
        beforeRows=baseline["rows"],
        afterRows=snapshot.pop("rows"),
        outcome="observed",
        baseline=q.baseline,
        compId=q.comp_id,
    )
    return record(snapshot, baseline["name"], [{"op": "observe"} for _ in subjects], [])


def restore(ae, q: Restore):
    from .authoring import _host

    require_enabled()
    if not q.dry_run:
        authorize("destructive", confirm=q.confirm)
    rec = _read(q.receipt_id)
    if not rec["project"] or rec["outcome"] not in ("applied", "observed"):
        raise ValueError("restore requires a successful edit in a saved project")
    entries = []
    for index in q.indices:
        if index >= len(rec["entries"]) or not rec["entries"][index]["restorable"]:
            raise ValueError("unsupported or unchanged property")
        entries.append(rec["entries"][index])
    guard = {"receipt": q.receipt_id, "indices": q.indices}
    if q.expected is not None and any(q.expected.get(k) != v for k, v in guard.items()):
        raise ValueError("changed restore selection")
    if not q.dry_run and not q.expected.get("state"):
        raise ValueError("preflight expected.state required")
    data = dict(
        project=rec["project"],
        compName=rec["compName"],
        step=rec["step"],
        entries=entries,
        dry=q.dry_run,
        expected=q.expected["state"] if q.expected else None,
    )
    if len(json.dumps(data, ensure_ascii=True)) > 1400000:
        raise ValueError("restore a smaller selection")
    result = _host(ae, rec["compId"], data, _RESTORE)
    if q.dry_run and result.get("ok"):
        result["expected"] = {**guard, "state": result["state"]}
        result["properties"] = [e["before"]["target"] for e in entries]
    elif not q.dry_run:
        result = record(
            result,
            "Restore selected properties",
            [{"op": "restore"}] * len(entries),
            [],
            restored_from=q.receipt_id,
        )
    return result
