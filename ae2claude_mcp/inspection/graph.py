"""A directed dependency graph. Edges point from the input to the user of that input."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .host import Id, Request, jsx


class Graph(Request):
    item_id: Id | None = None
    layer_id: Id | None = None
    direction: Literal["downstream", "upstream", "both"] = "downstream"
    max_nodes: Annotated[int, Field(ge=1, le=8000)] = 2000
    max_properties: Annotated[int, Field(ge=1, le=100000)] = 25000
    max_depth: Annotated[int, Field(ge=1, le=64)] = 24

    @model_validator(mode="after")
    def valid(self):
        if self.item_id and self.layer_id:
            raise ValueError("choose one item_id or layer_id as the impact root")
        return self


_COLLECT = r"""
var o={ok:true,revision:p.revision,nodes:[],edges:[],expressions:[],limits:[],visited:0},
    remaining=196608, cap=q.maxNodes;
// Layer.numProperties only enumerates indexed groups. Transform, text and
// other named groups must be requested explicitly, even on hidden layers.
var namedGroups=['ADBE Transform Group','ADBE Text Properties','ADBE Root Vectors Group',
    'ADBE Material Options Group','ADBE Camera Options Group','ADBE Light Options Group',
    'ADBE Audio Group','ADBE Time Remapping','ADBE Layer Overrides','ADBE Extrsn Options Group',
    'ADBE Plane Options Group','ADBE Vector Materials Group','ADBE Marker'];
function limit(k){for(var i=0;i<o.limits.length;i++)if(o.limits[i]===k)return;o.limits.push(k);}
function edge(a,b,k,where){
    if(o.edges.length>=cap*8){limit('edge_budget');return;}
    var e={from:a,to:b,kind:k};if(where)e.path=where;o.edges.push(e);
}
function scan(l,id) {
    if(o.visited>=q.maxProps){limit('property_budget');return;}
    var stack=[{p:l,path:[]}];
    for(var g=0;g<namedGroups.length;g++){
        try{
            var child=l.property(namedGroups[g]);
            if(child)stack.push({p:child,path:[namedGroups[g]]});
        }catch(optionalGroupUnavailable){}
    }
    while(stack.length) {
        if(o.visited>=q.maxProps){limit('property_budget');return;}
        var a=stack.pop(),v=a.p;o.visited++;
        try{
            if(v.propertyType===PropertyType.PROPERTY) {
                if(v.propertyValueType===PropertyValueType.LAYER_INDEX){
                    var idx=v.value;
                    if(idx>0 && idx<=l.containingComp.numLayers)
                        edge('layer:'+l.containingComp.layer(idx).id,id,'layer-control',a.path);
                    if(v.isTimeVarying)limit('time_varying_layer_reference_at_current_time');
                }
                if(v.canSetExpression && v.expressionEnabled && v.expression) {
                    var expr=String(v.expression);
                    if(expr.length>remaining || o.expressions.length>=2048)limit('expression_budget');
                    else{
                        remaining-=expr.length;
                        o.expressions.push({target:id,path:a.path,comp:l.containingComp.id,source:expr});
                    }
                }
            } else {
                for(var j=1;j<=v.numProperties;j++){
                    if(o.visited+stack.length>=q.maxProps){limit('property_budget');break;}
                    var child=v.property(j);
                    if(child)stack.push({p:child,path:a.path.concat([j-1])});
                }
            }
        }catch(e){limit('unreadable_property');}
    }
}
for(var i=1;i<=p.numItems;i++){
    if(i>10000 || o.nodes.length>=cap){limit('node_budget');break;}
    var c=p.item(i),key='item:'+c.id;
    if(c instanceof FolderItem)continue;
    o.nodes.push({key:key,id:c.id,kind:c instanceof CompItem?'comp':'footage',name:c.name});
    if(!(c instanceof CompItem))continue;
    var sceneInputs=[],surfaces=[],adjustments=[];
    for(var j=1;j<=c.numLayers;j++){
        if(o.nodes.length>=cap){limit('node_budget');break;}
        var l=c.layer(j),id='layer:'+l.id;
        o.nodes.push({key:id,id:l.id,kind:'layer',name:l.name,comp:c.id,index:j,
                      enabled:l.enabled,inPoint:l.inPoint,outPoint:l.outPoint});
        edge(id,key,'composite');
        if(l instanceof CameraLayer)sceneInputs.push([id,'camera']);
        else if(l instanceof LightLayer)sceneInputs.push([id,'light']);
        else if(l.hasVideo&&!l.nullLayer){
            if(l.threeDLayer)surfaces.push(id);
            for(var a=0;a<adjustments.length;a++){
                if(o.edges.length>=cap*8){limit('edge_budget');break;}
                edge(id,adjustments[a],'adjustment-input');
            }
            if(l.adjustmentLayer)adjustments.push(id);
        }
        if(l.source)edge('item:'+l.source.id,id,'source');
        if(l.parent)edge('layer:'+l.parent.id,id,'parent');
        try{if(l.trackMatteLayer)edge('layer:'+l.trackMatteLayer.id,id,'track-matte');}
        catch(e){limit('track_matte_api');}
        var masks=l.property('ADBE Mask Parade');
        if(masks)for(var m=1;m<=masks.numProperties;m++){
            if(o.nodes.length>=cap){limit('node_budget');break;}
            var mask='mask:'+l.id+':'+m;
            o.nodes.push({key:mask,kind:'mask',layer:l.id,index:m,name:masks.property(m).name});
            edge(mask,id,'mask');
        }
        scan(l,id);
    }
    for(var k=0;k<sceneInputs.length;k++)for(var b=0;b<surfaces.length;b++){
        if(o.edges.length>=cap*8){limit('edge_budget');break;}
        edge(sceneInputs[k][0],surfaces[b],sceneInputs[k][1]);
    }
}
for(var i=1;i<=p.renderQueue.numItems;i++){
    if(o.nodes.length>=cap){limit('node_budget');break;}
    try{
        var job=p.renderQueue.item(i),comp=job.comp;
        o.nodes.push({key:'render:'+i,kind:'renderQueue',index:i,comp:comp.id,name:comp.name,
                      status:String(job.status)});
        edge('item:'+comp.id,'render:'+i,'render-queue');
    }catch(err){limit('unreadable_render_item');}
}
return JSON.stringify(o);
"""

# Only match a static subset. Strings and comments outside arguments cannot grant
# a dependency, and ambiguous/dynamic calls are reported, never evaluated.
_TOKEN = re.compile(
    r"""(?P<comment>//[^\n\r]*|/\*[\s\S]*?\*/)|(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
    r"""|(?P<name>[$\w]+)|(?P<symbol>[^\s])"""
)


def _references(source):
    parts = [(m.lastgroup, m.group()) for m in _TOKEN.finditer(source) if m.lastgroup != "comment"]
    for i, (kind, name) in enumerate(parts):
        if kind != "name" or name not in ("comp", "footage", "layer"):
            continue
        if parts[i + 1 : i + 2] != [("symbol", "(")]:
            continue
        target = None
        if parts[i + 3 : i + 4] == [("symbol", ")")]:
            tok, val = parts[i + 2]
            if tok == "string":
                candidate = val[1:-1]
                if not re.search(r"""\\[^'"\\]""", candidate):
                    target = re.sub(r"""\\(['"\\])""", r"\1", candidate)
            elif name == "layer" and val.isascii() and val.isdecimal() and len(val) < 10:
                target = int(val)
        context = None
        if name == "layer" and i and parts[i - 1][1] == ".":
            if (
                i >= 5
                and parts[i - 5][1] == "comp"
                and parts[i - 4][1] == "("
                and parts[i - 2][1] == ")"
            ):
                context = (
                    re.sub(r"""\\(['"\\])""", r"\1", parts[i - 3][1][1:-1])
                    if parts[i - 3][0] == "string"
                    else False
                )
            elif i < 2 or parts[i - 2][1] != "thisComp":
                context = False
        yield name, target, context


def build(raw: dict, q: Graph) -> dict:
    nodes = {n["key"]: n for n in raw["nodes"]}
    lookup = defaultdict(list)
    for node in nodes.values():
        if node["kind"] in ("comp", "footage"):
            lookup[node["kind"], node["name"]].append(node["key"])
        if node["kind"] == "layer":
            for ref in (node["name"], node["index"]):
                lookup[node["comp"], ref].append(node["key"])
    edges = list(raw["edges"])
    unresolved = []
    limits = list(raw["limits"])
    for prop in raw["expressions"]:
        for name, target, context in _references(prop["source"]):
            if len(edges) >= q.max_nodes * 8:
                if "edge_budget" not in limits:
                    limits.append("edge_budget")
                break
            key = name
            if name == "layer":
                key = prop["comp"]
                if context is not None:
                    comp = lookup.get(("comp", context), [])
                    key = nodes[comp[0]]["id"] if len(comp) == 1 else None
            ids = lookup.get((key, target), [])
            if len(ids) == 1:
                edges.append(
                    {"from": ids[0], "to": prop["target"], "kind": "expression", "path": prop["path"]}
                )
            elif len(unresolved) < 256:
                unresolved.append(
                    {
                        "target": prop["target"],
                        "path": prop["path"],
                        "call": name,
                        "reason": "ambiguous" if ids else "dynamic_or_missing",
                    }
                )
            elif "unresolved_budget" not in limits:
                limits.append("unresolved_budget")
    known = [e for e in edges if e["from"] in nodes and e["to"] in nodes]
    if len(known) != len(edges):
        limits.append("unscanned_reference")
    root = f"item:{q.item_id}" if q.item_id else f"layer:{q.layer_id}" if q.layer_id else None
    if root and root not in nodes:
        raise ValueError("root not found within scan budget")
    visible = set() if root else set(nodes)
    distances = {}
    if root:
        for direction in ("upstream", "downstream"):
            if q.direction not in (direction, "both"):
                continue
            adjacent = defaultdict(set)
            for e in known:
                a, b = e["from"], e["to"]
                if direction == "upstream":
                    a, b = b, a
                adjacent[a].add(b)
            distances[direction] = dist = {root: 0}
            queue = deque([root])
            while queue:
                a = queue.popleft()
                for b in sorted(adjacent[a]):
                    if b in dist:
                        continue
                    if dist[a] >= q.max_depth:
                        if "depth_budget" not in limits:
                            limits.append("depth_budget")
                        continue
                    dist[b] = dist[a] + 1
                    queue.append(b)
            visible.update(dist)
    return {
        "ok": True,
        "root": root,
        "revision": raw["revision"],
        "distances": distances,
        "compositions": [n["id"] for k, n in nodes.items() if k in visible and n["kind"] == "comp"],
        "renderQueue": [
            n["index"] for k, n in nodes.items() if k in visible and n["kind"] == "renderQueue"
        ],
        "nodes": [n for k, n in nodes.items() if k in visible],
        "edges": [e for e in known if e["from"] in visible and e["to"] in visible],
        "coverage": {
            "nodesScanned": len(nodes),
            "propertiesScanned": raw["visited"],
            "truncated": bool(limits),
            "limitations": limits,
            "expressionScope": "enabled literal comp/footage/layer references only",
            "unresolved": unresolved,
            "impact": "potential, including hidden or non-overlapping layers",
        },
    }


def dependencies(ae, q: Graph):
    raw = jsx(ae, _COLLECT, maxNodes=q.max_nodes, maxProps=q.max_properties)
    return build(raw, q)
