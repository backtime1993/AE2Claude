"""Single-dispatch authoring and revision-aware collaboration for After Effects."""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock
from typing import Annotated, Literal, Union
import json
import uuid
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from .properties import normalize_path

Identifier = Annotated[int, Field(strict=True, ge=1)]
Reference = Identifier | Annotated[str, Field(pattern=r"^@[a-zA-Z][a-zA-Z0-9_]{0,39}$")]
Number = Annotated[float, Field(allow_inf_nan=False)]
Value = Number | Annotated[list[Number], Field(min_length=1, max_length=4)]

class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

class Create(Record):
    op: Literal["create"]
    ref: Annotated[str, Field(pattern=r"^@[a-zA-Z][a-zA-Z0-9_]{0,39}$")]
    kind: Literal["text","box_text","null","shape","solid","adjustment","footage"]
    name: Annotated[str, Field(min_length=1, max_length=255)]
    text: str = ""
    box: tuple[Number, Number] = (640,180)
    color: tuple[Number,Number,Number] = (1,1,1)
    item_id: Identifier | None = None

    @model_validator(mode="after")
    def creation(self):
        if min(self.box)<=0 or min(self.color)<0 or max(self.color)>1 or (self.kind=="footage")!=(self.item_id is not None):
            raise ValueError("invalid layer size, color or footage item")
        return self

class Layer(Record):
    op: Literal["layer"]
    layer: Reference
    parent: Reference | None = None
    matte: Reference | None = None
    matte_type: Literal["ALPHA","ALPHA_INVERTED","LUMA","LUMA_INVERTED"] = "ALPHA"
    blend: Annotated[str, Field(pattern="^[A-Z_]+$")] | None = None
    in_frame: int | None = None
    out_frame: int | None = None
    three_d: bool | None = None
    collapse: bool | None = None

class Prop(Record):
    layer: Reference
    path: list[str|int]

    @model_validator(mode="after")
    def valid_path(self):
        normalize_path(self.path)
        return self

class SetValue(Prop):
    op: Literal["set"]
    value: Value

class Effect(Record):
    op: Literal["effect"]
    layer: Reference
    match_name: Annotated[str, Field(min_length=1,max_length=255)]

class Expression(Prop):
    op: Literal["expression"]
    source: Annotated[str, Field(max_length=16000)]

class ImportLayer(Record):
    op: Literal["import"]
    ref: Annotated[str, Field(pattern=r"^@[a-zA-Z][a-zA-Z0-9_]{0,39}$")]
    file: str
    mode: Literal["footage","composition","cropped_layers"] = "footage"

class Preset(Record):
    op: Literal["preset"]
    layer: Reference
    file: str

class CenterAnchor(Record):
    op: Literal["center_anchor"]
    layer: Reference

class EffectEdit(Record):
    op: Literal["effect_edit"]
    layer: Reference
    index: Annotated[int,Field(ge=1)]
    action: Literal["enable","disable","delete","reorder"]
    to_index: Annotated[int,Field(ge=1)] | None = None

class Mask(Record):
    op: Literal["mask"]
    layer: Reference
    action: Literal["create","update","delete"]
    index: Annotated[int,Field(ge=1)] | None = None
    name: str | None = None
    vertices: list[tuple[Number,Number]] | None = None
    in_tangents: list[tuple[Number,Number]] | None = None
    out_tangents: list[tuple[Number,Number]] | None = None
    closed: bool = True
    feather: list[Number] | None = None
    feather_segments: list[int] | None = None
    feather_locations: list[Number] | None = None
    feather_types: list[int] | None = None

    @model_validator(mode="after")
    def shape(self):
        if self.action!="create" and not self.index:raise ValueError("mask index required")
        if self.action=="create" and not self.vertices:raise ValueError("vertices required")
        if self.vertices and not 2<=len(self.vertices)<=4096:raise ValueError("mask vertex count 2..4096")
        for t in (self.in_tangents,self.out_tangents):
            if t is not None and len(t)!=len(self.vertices or []):raise ValueError("one tangent per vertex")
        arrays=[self.feather,self.feather_segments,self.feather_locations,self.feather_types]
        if any(a is not None for a in arrays) and (any(a is None for a in arrays) or len({len(a) for a in arrays})!=1):
            raise ValueError("feather radii, segments, relative locations and types must be supplied together")
        return self

class Marker(Record):
    op: Literal["markers"]
    layer: Reference | None = None
    frames: Annotated[dict[int,str], Field(min_length=1,max_length=1024)]

class Key(Record):
    frame: Annotated[int, Field(strict=True)]
    value: Value
    interpolation: Literal["linear","bezier","hold"] = "linear"
    in_ease: list[tuple[Number,Number]] | None = None
    out_ease: list[tuple[Number,Number]] | None = None
    in_tangent: list[Number] | None = None
    out_tangent: list[Number] | None = None
    roving: bool | None = None
    auto_bezier: bool | None = None
    continuous: bool | None = None

    @model_validator(mode="after")
    def pairs(self):
        if (self.in_tangent is None)!=(self.out_tangent is None) or (self.in_ease is None)!=(self.out_ease is None):
            raise ValueError("supply both incoming and outgoing tangent/ease")
        for speed,influence in (self.in_ease or [])+(self.out_ease or []):
            if not .1<=influence<=100:raise ValueError("AE ease influence is a percentage in 0.1..100")
        return self

class Curve(Prop):
    op: Literal["curve"]
    separate: bool | None = None
    axis: Annotated[int,Field(ge=0,le=2)] | None = None
    keys: Annotated[list[Key],Field(max_length=4096)] = Field(default_factory=list)
    delete_frames: Annotated[list[int],Field(max_length=4096)] = Field(default_factory=list)
    bezier: tuple[Number,Number,Number,Number] | None = None

    @model_validator(mode="after")
    def valid_keys(self):
        if len({k.frame for k in self.keys})!=len(self.keys) or self.keys!=sorted(self.keys,key=lambda k:k.frame):
            raise ValueError("curve frames must increase")
        if len(set(self.delete_frames)) != len(self.delete_frames) or set(self.delete_frames) & {k.frame for k in self.keys}:
            raise ValueError("duplicate or overlapping curve destinations")
        if any(k.roving for k in self.keys):
            raise ValueError("roving keys cannot guarantee integer frames")
        if self.bezier:
            x1,y1,x2,y2=self.bezier
            if not 0.001<=x1<=1 or not 0<=x2<=.999 or len(self.keys)<2 or any(type(k.value) is not float or k.in_ease or k.interpolation=="hold" for k in self.keys):
                raise ValueError("CSS easing requires scalar keys and representable AE handles")
        return self

Action = Annotated[Union[Create,Layer,SetValue,Effect,EffectEdit,Expression,Marker,Curve,ImportLayer,Preset,CenterAnchor,Mask],Field(discriminator="op")]
Actions = Annotated[list[Action],Field(min_length=1,max_length=256)]

_COMMON = """
function resolveLayer(ref) {
    var l=typeof ref==="string"?refs[ref]:pr.layerByID(ref);
    if (!l || l.containingComp.id!==c.id)throw Error("layer not in target comp: "+ref);
    return l;
}
function property(l,path){
    for(var i=0;i<path.length;i++){
        var s=path[i];
        if(typeof s==="number")l=l.property(s+1);
        else {
            var hit=null;
            for(var j=1;j<=l.numProperties;j++)if(l.property(j).matchName===s){
                if(hit)throw Error("ambiguous property: "+s);
                hit=l.property(j);
            }
            l=hit || l.property(s);
        }
        if(!l)throw Error("property not found: "+s);
    }
    return l;
}
function identity(){
    return {project:pr.file?pr.file.fsName:null,revision:pr.revision,compId:c.id,activeId:pr.activeItem?pr.activeItem.id:null};
}
"""
_PLAN = """
var refs={}, imports={}, completed=0, applied=false, ids={}, verifiedKeys=0, verifiedDeletes=0;
function onFrame(p,frame) {
    if(!p.numKeys)return 0;
    var n=p.nearestKeyIndex(frame*c.frameDuration);
    return Math.abs(p.keyTime(n)/c.frameDuration-frame)<=0.001?n:0;
}
function equalValue(a,b) {
    if(b instanceof Array){
        if(!(a instanceof Array)||a.length!==b.length)return false;
        for(var z=0;z<b.length;z++)if(!equalValue(a[z],b[z]))return false;
        return true;
    }
    return typeof a==="number" && Math.abs(a-b)<=0.00001*Math.max(1,Math.abs(b));
}
function verifyCurves() {
    for(var j=0;j<q.ops.length;j++){
        var o=q.ops[j]; if(o.op!=="curve")continue;
        var p=property(resolveLayer(o.layer),o.path);
        if(o.axis!=null)p=p.getSeparationFollower(o.axis);
        for(var i=0;i<o.keys.length;i++){
            var k=o.keys[i], n=onFrame(p,k.frame);
            if(!n || !equalValue(p.keyValue(n),k.value))throw Error("key_readback_failed:"+j+":"+k.frame);
            verifiedKeys++;
        }
        for(var i=0;i<o.delete_frames.length;i++){
            if(onFrame(p,o.delete_frames[i]))throw Error("key_delete_failed:"+j+":"+o.delete_frames[i]);
            verifiedDeletes++;
        }
    }
}
function validate(o){
    if((o.op==="import"||o.op==="preset")&&!new File(o.file).exists)throw Error("file missing: "+o.file);
    if(o.op==="import"){
        var io=new ImportOptions(new File(o.file));
        var mode=ImportAsType.FOOTAGE;
        if(o.mode==="composition")mode=ImportAsType.COMP;
        else if(o.mode==="cropped_layers")mode=ImportAsType.COMP_CROPPED_LAYERS;
        if(io.importAs!=mode){if(!io.canImportAs(mode))throw Error("unavailable import mode");io.importAs=mode;}
        imports[o.ref]=io;return;
    }
    if(o.op==="create"){
        if(o.item_id && !pr.itemByID(o.item_id))throw Error("source item not found");
        return;
    }
    if(o.blend && typeof BlendingMode[o.blend]!=="number" && !BlendingMode[o.blend])throw Error("unknown blend mode");
    if(typeof o.parent==="number")resolveLayer(o.parent);
    if(typeof o.matte==="number")resolveLayer(o.matte);
    if(typeof o.layer!=="number")return;
    var l=resolveLayer(o.layer);
    if(l.locked)throw Error("layer locked: "+l.id);
    if(o.path)property(l,o.path);
    if(o.op==="effect"&&!l.property("ADBE Effect Parade").canAddProperty(o.match_name))throw Error("unavailable effect");
}
function ease(a){var v=[];for(var j=0;j<a.length;j++)v.push(new KeyframeEase(a[j][0],a[j][1]));return v;}
function curve(p,o){
    if(o.separate!=null && p.dimensionsSeparated!==o.separate){p.dimensionsSeparated=o.separate;applied=true;}
    if(o.axis!=null)p=p.getSeparationFollower(o.axis);
    var step=c.frameDuration,k,i,idx,t;
    for(i=0;i<o.delete_frames.length;i++){
        t=o.delete_frames[i]*step;if(!p.numKeys)continue;idx=p.nearestKeyIndex(t);
        if(Math.abs(p.keyTime(idx)-t)<step/1000){p.removeKey(idx);applied=true;}
    }
    for(i=0;i<o.keys.length;i++){k=o.keys[i];p.setValueAtTime(k.frame*step,k.value);applied=true;}
    for(i=0;i<o.keys.length;i++){
        k=o.keys[i];idx=p.nearestKeyIndex(k.frame*step);
        var type=KeyframeInterpolationType[o.bezier?"BEZIER":k.interpolation.toUpperCase()];
        p.setInterpolationTypeAtKey(idx,type,type);
        if(k.in_ease)p.setTemporalEaseAtKey(idx,ease(k.in_ease),ease(k.out_ease));
        if(k.in_tangent)p.setSpatialTangentsAtKey(idx,k.in_tangent,k.out_tangent);
        if(k.continuous!=null)p.setTemporalContinuousAtKey(idx,k.continuous);
        if(k.auto_bezier!=null)p.setTemporalAutoBezierAtKey(idx,k.auto_bezier);
        if(k.roving!=null)p.setRovingAtKey(idx,k.roving);
        if(o.bezier){
            var b=o.bezier,prev=i?o.keys[i-1]:k,next=i+1<o.keys.length?o.keys[i+1]:k;
            var vin=i?(k.value-prev.value)/((k.frame-prev.frame)*step):0;
            var vout=i+1<o.keys.length?(next.value-k.value)/((next.frame-k.frame)*step):0;
            p.setTemporalEaseAtKey(idx,[new KeyframeEase(vin*(1-b[3])/(1-b[2]),100*(1-b[2]))],
                [new KeyframeEase(vout*b[1]/b[0],100*b[0])]);
        }
    }
}
function apply(o){
    var l,p;
    if(o.op==="import"){
        var it=pr.importFile(imports[o.ref]);applied=true;l=c.layers.add(it);
        refs[o.ref]=l;ids[o.ref]=l.id;return;
    }
    if(o.op==="create"){
        if(o.kind==="text")l=c.layers.addText(o.text);
        else if(o.kind==="box_text")l=c.layers.addBoxText(o.box,o.text);
        else if(o.kind==="shape")l=c.layers.addShape();
        else if(o.kind==="null")l=c.layers.addNull();
        else if(o.kind==="footage")l=c.layers.add(pr.itemByID(o.item_id));
        else l=c.layers.addSolid(o.color,o.name,c.width,c.height,c.pixelAspect);
        applied=true;
        if(o.kind==="adjustment")l.adjustmentLayer=true;
        l.name=o.name;refs[o.ref]=l;ids[o.ref]=l.id;return;
    }
    l=o.layer==null?null:resolveLayer(o.layer);
    if(o.op==="center_anchor"){
        var g=l.property("ADBE Transform Group"),a=g.property("ADBE Anchor Point"),pos=g.property("ADBE Position");
        if(l.threeDLayer||(l.parent&&l.parent.threeDLayer)||pos.dimensionsSeparated||a.numKeys||pos.numKeys||a.expressionEnabled||pos.expressionEnabled)
            throw Error("static 2D anchor and position required");
        var r=l.sourceRectAtTime(c.time,false),target=[r.left+r.width/2,r.top+r.height/2];
        var src=l.sourcePointToComp(a.value),dst=l.sourcePointToComp(target);
        if(l.parent){src=l.parent.compPointToSource(src);dst=l.parent.compPointToSource(dst);}
        var v=pos.value;a.setValue(target);applied=true;pos.setValue([v[0]+dst[0]-src[0],v[1]+dst[1]-src[1]]);return;
    }
    if(o.op==="preset"){
        var old=c.selectedLayers;
        try{for(var i=0;i<old.length;i++)old[i].selected=false;l.selected=true;l.applyPreset(new File(o.file));applied=true;}
        finally{l.selected=false;for(var i=0;i<old.length;i++)old[i].selected=true;}
        return;
    }
    if(o.op==="effect_edit"){
        var group=l.property("ADBE Effect Parade"),fx=group.property(o.index);
        if(!fx)throw Error("effect index missing");
        if(o.action==="delete")fx.remove();else if(o.action==="reorder")fx.moveTo(o.to_index);
        else fx.enabled=o.action==="enable";applied=true;return;
    }
    if(o.op==="mask"){
        var group=l.property("ADBE Mask Parade"),m=o.action==="create"?group.addProperty("ADBE Mask Atom"):group.property(o.index);
        if(!m)throw Error("mask index missing");if(o.action==="create")applied=true;
        if(o.action==="delete"){m.remove();applied=true;return;}
        if(o.name!=null){m.name=o.name;applied=true;}
        var path=m.property("ADBE Mask Shape"),sh=path.value;
        if(o.vertices){sh.closed=o.closed;sh.vertices=o.vertices;var zeros=[];for(var i=0;i<o.vertices.length;i++)zeros.push([0,0]);
            sh.inTangents=o.in_tangents||zeros;sh.outTangents=o.out_tangents||zeros;}
        if(o.feather!=null){sh.featherSegLocs=o.feather_segments;sh.featherRelSegLocs=o.feather_locations;sh.featherTypes=o.feather_types;sh.featherRadii=o.feather;}
        path.setValue(sh);applied=true;return;
    }
    if(o.op==="layer"){
        if(o.parent!=null){l.parent=resolveLayer(o.parent);applied=true;}
        if(o.three_d!=null){l.threeDLayer=o.three_d;applied=true;}
        if(o.collapse!=null){l.collapseTransformation=o.collapse;applied=true;}
        if(o.blend){l.blendingMode=BlendingMode[o.blend];applied=true;}
        if(o.matte!=null){l.setTrackMatte(resolveLayer(o.matte),TrackMatteType[o.matte_type]);applied=true;}
        if(o.out_frame!=null){l.outPoint=o.out_frame*c.frameDuration;applied=true;}
        if(o.in_frame!=null){l.inPoint=o.in_frame*c.frameDuration;applied=true;}
    } else if(o.op==="effect"){l.property("ADBE Effect Parade").addProperty(o.match_name);applied=true;}
    else if(o.op==="markers"){p=l?l.property("ADBE Marker"):c.markerProperty;
        for(var f in o.frames)if(o.frames.hasOwnProperty(f)){p.setValueAtTime(Number(f)*c.frameDuration,new MarkerValue(o.frames[f]));applied=true;}}
    else {p=property(l,o.path);
        if(o.op==="set"){p.setValue(o.value);applied=true;}
        else if(o.op==="expression"){p.expression=o.source;applied=true;if(p.expressionError)throw Error(p.expressionError);}
        else curve(p,o);
    }
}
var before=identity(), expected=q.expected;
if(expected && (expected.revision!==before.revision||expected.project!==before.project||expected.compId!==before.compId||expected.activeId!==before.activeId||
    (expected.time!=null && Math.abs(c.time-expected.time)>0.000001)))
    return JSON.stringify({ok:false,error:"revision_conflict",outcome:"not_started",current:before});
for(var i=0;i<q.ops.length;i++)validate(q.ops[i]);
if(q.dry)return JSON.stringify({ok:true,dryRun:true,scope:"static and existing targets",state:before});
var previousRows=historyRead(q.historyTargets);
app.beginUndoGroup(q.name);
var error=null;
try{
    for(var i=0;i<q.ops.length;i++){apply(q.ops[i]);completed++;}
    verifyCurves();
    if(q.fullArea){
        if(c.workAreaStart!==0){c.workAreaStart=0;applied=true;}
        if(Math.abs(c.workAreaDuration-c.duration)>0.000001){c.workAreaDuration=c.duration;applied=true;}
        if(Math.abs(c.workAreaStart)>0.000001 || Math.abs(c.workAreaDuration-c.duration)>0.000001)
            throw Error("work_area_readback_failed");
    }
}
catch(e){error=String(e);}
finally{app.endUndoGroup();}
return JSON.stringify({ok:error===null,error:error,completed:completed,layerIds:ids,singleUndoGroup:true,
    beforeRows:previousRows,afterRows:historyRead(q.historyTargets),compName:c.name,step:c.frameDuration,
    verifiedKeys:verifiedKeys,verifiedDeletes:verifiedDeletes,workArea:[c.workAreaStart,c.workAreaDuration],
    outcome:error?(applied?"partial":"not_started"):"applied",state:identity()});
"""

def _host(ae,comp_id,data,script):
    if type(comp_id) is not int or comp_id<0:raise ValueError("invalid comp id")
    payload=json.dumps(dict(data,comp=comp_id),ensure_ascii=True,allow_nan=False)
    raw=ae.run_jsx("(function(q){var pr=app.project,c=q.comp?pr.itemByID(q.comp):pr.activeItem;if(!(c instanceof CompItem))throw Error('composition not found');"+_COMMON+script+"})("+payload+")",timeout=120000)
    return json.loads(raw)

def plan_risk(operations):
    if any(op.get("op") in ("preset", "expression") or op.get("action") == "delete"
           or op.get("delete_frames") for op in operations):
        return "destructive"
    return "write"


def validate_operations(operations):
    ops=TypeAdapter(Actions).validate_python(operations)
    known=set()
    destinations=set()
    for op in ops:
        if isinstance(op,Curve):
            for frame in [k.frame for k in op.keys]+op.delete_frames:
                key=(op.layer,tuple(op.path),op.axis,frame)
                if key in destinations:
                    raise ValueError("duplicate curve destination across operations")
                destinations.add(key)
        if isinstance(op,(Create,ImportLayer)):
            if op.ref in known:raise ValueError("duplicate temporary layer reference")
            known.add(op.ref)
        for attr in ("layer","parent","matte"):
            v=getattr(op,attr,None)
            if isinstance(v,str) and v not in known:raise ValueError("reference must follow its creation")
    return [o.model_dump() for o in ops]


def apply(ae, comp_id, operations, dry_run=True, expected=None, name="AE2Claude", *, full_area=False):
    from . import history
    ops = validate_operations(operations)
    targets, skipped = history.targets(ops) if not dry_run else ([], [])
    result = _host(ae, comp_id, dict(ops=ops, dry=dry_run, expected=expected, name=name,
                                    fullArea=full_area, historyTargets=targets), history.CAPTURE + _PLAN)
    if dry_run:
        return result
    result = history.record(result, name, ops, skipped)
    if not full_area and result.get("ok"):
        from .review import attach
        attach("apply_plan", result)
    return result

_SNAPSHOT = """
var s=identity();s.time=c.time;s.workArea=[c.workAreaStart,c.workAreaDuration];s.activeTool=String(app.toolType);
s.projectSelection=[];s.layers={};s.properties={};s.selectedProperties=[];
for(var j=0;j<pr.selection.length;j++)s.projectSelection.push(pr.selection[j].id);
function sample(p){var x={name:p.name,matchName:p.matchName,keys:[],selectedKeys:[]};
    if(p.propertyType!==PropertyType.PROPERTY)return x;
    x.expression=p.canSetExpression?p.expression:null;
    function val(v){
        if(v instanceof Shape)return {vertices:v.vertices,inTangents:v.inTangents,outTangents:v.outTangents,closed:v.closed,
            featherRadii:v.featherRadii,featherSegments:v.featherSegLocs,featherLocations:v.featherRelSegLocs,featherTypes:v.featherTypes};
        if(v instanceof TextDocument){var t={text:v.text};var names=["font","fontSize","applyFill","fillColor","applyStroke","strokeColor","strokeWidth","tracking","leading","justification","baselineShift","horizontalScale","verticalScale"];
            for(var j=0;j<names.length;j++)try{var a=v[names[j]];t[names[j]]=(typeof a==="object"&&!(a instanceof Array))?String(a):a;}catch(e){}return t;}
        return v==null||typeof v==="string"||typeof v==="number"||typeof v==="boolean"||v instanceof Array?v:String(v);}
    x.value=val(p.value);x.totalKeys=p.numKeys;
    for(var i=1;i<=Math.min(p.numKeys,256);i++){
        var row=[p.keyTime(i),val(p.keyValue(i)),String(p.keyInInterpolationType(i)),String(p.keyOutInterpolationType(i))];
        try{var a=p.keyInTemporalEase(i),b=p.keyOutTemporalEase(i),ease=[];for(var j=0;j<a.length;j++)ease.push([a[j].speed,a[j].influence,b[j].speed,b[j].influence]);row.push(ease);}catch(e){}
        if(p.isSpatial){row.push(p.keyInSpatialTangent(i));row.push(p.keyOutSpatialTangent(i));}
        x.keys.push(row);}
    x.selectedKeys=p.selectedKeys;return x;}
for(var i=1;i<=Math.min(1024,c.numLayers);i++){var l=c.layer(i),fx=l.property("ADBE Effect Parade"),effects=[];
    if(fx)for(var j=1;j<=fx.numProperties;j++)effects.push([fx(j).matchName,fx(j).enabled]);
    s.layers[String(l.id)]={matchName:l.matchName,sourceId:l.source?l.source.id:null,matteId:l.trackMatteLayer?l.trackMatteLayer.id:null,name:l.name,index:i,parent:l.parent?l.parent.id:null,enabled:l.enabled,solo:l.solo,locked:l.locked,selected:l.selected,
       inPoint:l.inPoint,outPoint:l.outPoint,blend:String(l.blendingMode),effects:effects};
    var ps=l.selectedProperties;for(var j=0;j<ps.length&&s.selectedProperties.length<128;j++){var p=ps[j],path=[];
        for(var n=p;n&&n.propertyDepth>0;n=n.parentProperty)path.unshift(n.propertyIndex-1);
        var info=sample(p);s.selectedProperties.push({layerId:l.id,path:path,matchName:p.matchName,selectedKeys:info.selectedKeys});
        s.properties[l.id+"/"+path.join("/")]=info;
    }
}
for(var j=0;j<q.watch.length;j++){var t=q.watch[j];s.properties[t.layer_id+"/"+JSON.stringify(t.path)]=sample(property(resolveLayer(t.layer_id),t.path));}
s.truncated=c.numLayers>1024;return JSON.stringify(s);
"""
_snapshots=OrderedDict()
_lock=Lock()

def snapshot(ae,comp_id=0,watch=None,since=None):
    watch=watch or []
    if len(watch)>64:raise ValueError("at most 64 watched properties")
    for t in watch:
        if type(t.get("layer_id")) is not int or t["layer_id"]<=0:raise ValueError("invalid layer id")
        normalize_path(t["path"])
    data=_host(ae,comp_id,dict(watch=watch),_SNAPSHOT)
    key=uuid.uuid4().hex
    with _lock:
        before=_snapshots.get(since) if since else None
        if since and before is None:raise ValueError("unknown or expired snapshot id")
        _snapshots[key]=data
        if len(_snapshots)>24:_snapshots.popitem(last=False)
    result={"ok":True,"snapshotId":key,"snapshot":data,"expected":{k:data[k] for k in ("project","revision","compId","activeId")}}
    if before is not None:
        if (before["project"],before["compId"])!=(data["project"],data["compId"]):raise ValueError("snapshots target different projects/compositions")
        diff={}
        for k in data:
            if before.get(k)==data[k]:continue
            if k in ("properties","layers"):
                a,b=before[k],data[k]
                diff[k]={"added":sorted(b.keys()-a.keys()),"removed":sorted(a.keys()-b.keys()),"changed":{i:{"before":a[i],"after":b[i]} for i in a.keys()&b.keys() if a[i]!=b[i]}}
            else:diff[k]={"before":before.get(k),"after":data[k]}
        result["diff"]=diff
        if diff:
            from .agent_runtime import EVENTS
            EVENTS.emit("host.snapshot.changed",snapshotId=key,fields=sorted(diff))
    return result
