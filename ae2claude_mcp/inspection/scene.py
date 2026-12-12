"""Resolve instance paths at composition time. No temporary expressions or playhead edits."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from .host import COMP, Frame, Id, Target, jsx


class MapTime(Target):
    layer_path: Annotated[list[Id], Field(min_length=1, max_length=24)]
    frames: Annotated[list[Frame], Field(min_length=1, max_length=256)]

    @model_validator(mode="after")
    def bounded(self):
        if len(self.layer_path) * len(self.frames) > 1024:
            raise ValueError("at most 1024 time mappings")
        if len(set(self.layer_path)) != len(self.layer_path):
            raise ValueError("instance path contains a cycle")
        return self


_TIME = r"""
function active(l,t){
    return t>=Math.min(l.inPoint,l.outPoint)-1e-8 && t<Math.max(l.inPoint,l.outPoint)-1e-8;
}
function mapping(l,t){
    var c=l.containingComp,s=l.source,has=s!=null,isComp=has && s instanceof CompItem;
    var still=has&&!isComp&&s.mainSource&&s.mainSource.isStill;
    var remap=has&&l.timeRemapEnabled, st=null, method='generated';
    if(has){
        if(still){st=0;method='still';}
        else if(remap){
            var tr=l.property('ADBE Time Remapping');
            st=tr.valueAtTime(t,false);
            if(tr.expressionError)throw Error('time_remap_expression_error');
            method=tr.expressionEnabled?'remap-expression':'remap';
        }else{
            st=(t-l.startTime)*100/l.stretch;
            // AE sourceTime() samples the preceding interval on reversed layers.
            // Tested at 23.976/24/25/30/60 fps and -50/-100/-150% stretch.
            if(l.stretch<0)st-=1/3000;
            method=l.stretch<0?'reverse':'stretch';
        }
        if(!isFinite(st))throw Error('invalid_source_time');
    }
    var step=has&&!still?s.frameDuration:null;
    var pos=step?st/step:null, index=step?Math.floor(pos+1e-6):null;
    var preserve=isComp && s.preserveNestedFrameRate;
    var next=preserve && step ? index*step:st;
    return {compId:c.id,layerId:l.id,name:l.name,time:t,inSpan:active(l,t),enabled:l.enabled,
        method:method,stretch:l.stretch,sourceId:has?s.id:null,sourceName:has?s.name:null,
        sourceKind:isComp?'comp':(still?'still':(has?'footage':'generated')),sourceTime:st,
        sourceFramePosition:pos,sourceFrame:index,sourceStep:step,sampleTime:next,
        preserveNestedFrameRate:!!preserve,frameBlending:!!(c.frameBlending&&l.frameBlending),
        motionBlur:!!(c.motionBlur&&l.motionBlur),
        sourceInRange:!has||!!still||(st>=-1e-8&&st<s.duration-1e-8)};
}
"""

_MAPPING = (
    COMP
    + _TIME
    + r"""
var path=[],ref=c,rows=[];
for(var j=0;j<q.path.length;j++){
    var l=p.layerByID(q.path[j]);
    if(!l||l.containingComp.id!==ref.id)throw Error('layer_not_in_instance_path:'+q.path[j]);
    path.push(l);
    if(j+1<q.path.length){
        if(!(l.source instanceof CompItem))throw Error('expected_precomp:'+l.id);
        ref=l.source;
    }
}
for(var f=0;f<q.frames.length;f++){
    var frame=q.frames[f], t=frame*c.frameDuration, chain=[],status='resolved',mixed=false;
    if(t>=c.duration-1e-8)throw Error('frame_out_of_range:'+frame);
    for(var k=0;k<path.length;k++){
        var m=mapping(path[k],t);chain.push(m);
        mixed=mixed||m.frameBlending||m.motionBlur;
        if(!m.inSpan){status='outside_layer_span';break;}
        if(!m.sourceInRange){status='outside_source_span';break;}
        if(m.sourceKind==='generated'){status='no_source';break;}
        t=m.sampleTime;
    }
    rows.push({frame:frame,chain:chain,status:status,multipleSamplesPossible:mixed});
}
return JSON.stringify({ok:true,compId:c.id,revision:p.revision,frames:rows,step:c.frameDuration});
"""
)

_SCENE = (
    COMP
    + _TIME
    + r"""
var t=q.time;
if(t<0||t>=c.duration)throw Error('time_outside_comp');
var a={ok:true,revision:p.revision,compId:c.id,compName:c.name,time:t,width:c.width,height:c.height,
       step:c.frameDuration,pixelAspect:c.pixelAspect,camera:null,layers:[],truncated:false,
       workingSpace:p.workingSpace,bitsPerChannel:p.bitsPerChannel,linearize:!!p.linearizeWorkingSpace};
if(c.numLayers>10000)throw Error('composition_layer_budget');
var solo=false;
for(var i=1;i<=c.numLayers;i++){
    var l=c.layer(i);
    if(l.solo)solo=true;
    if(!a.camera&&(l instanceof CameraLayer)&&l.enabled&&active(l,t)){
        var zoom=l.property('ADBE Camera Options Group').property('ADBE Camera Zoom').valueAtTime(t,false);
        a.camera={id:l.id,zoom:zoom,name:l.name};
    }
}
function describe(l){
    if(l instanceof CameraLayer||l instanceof LightLayer)throw Error('non_image_layer:'+l.id);
    var r=mapping(l,t),s=l.source,w=l.width,h=l.height,
        rect={left:0,top:0,width:w,height:h};
    if(l instanceof TextLayer || l instanceof ShapeLayer)rect=l.sourceRectAtTime(t,true);
    r.rect=[rect.left,rect.top,rect.left+rect.width,rect.top+rect.height];
    r.width=w;r.height=h;r.pixelAspect=s?s.pixelAspect:1;r.index=l.index;
    r.threeD=!!l.threeDLayer;r.collapse=!!(s instanceof CompItem&&l.collapseTransformation);
    r.opacity=l.property('ADBE Transform Group').property('ADBE Opacity').valueAtTime(t,false);
    r.solo=l.solo;r.guide=l.guideLayer;r.adjustment=l.adjustmentLayer;
    r.blend=String(l.blendingMode);r.normal=l.blendingMode===BlendingMode.NORMAL;
    r.matte=l.trackMatteLayer?l.trackMatteLayer.id:null;r.effectsActive=l.effectsActive;
    r.isText=l instanceof TextLayer;r.isShape=l instanceof ShapeLayer;
    r.visibleCandidate=!!(r.enabled&&r.inSpan&&(!solo||l.solo)&&!r.guide&&!l.nullLayer&&r.opacity>0);
    var fx=l.property('ADBE Effect Parade');
    r.effects=[];
    if(fx)for(var j=1;j<=Math.min(fx.numProperties,128);j++){
        var e=fx.property(j);
        r.effects.push({index:j-1,matchName:e.matchName,name:e.name,enabled:e.enabled});
    }
    r.effectsTruncated=!!fx&&fx.numProperties>128;
    return r;
}
if(q.layers.length){
    for(var i=0;i<q.layers.length;i++){
        var l=p.layerByID(q.layers[i]);
        if(!l||l.containingComp.id!==c.id)throw Error('layer_not_in_comp');
        a.layers.push(describe(l));
    }
}else{
    for(var i=1;i<=c.numLayers;i++){
        var l=c.layer(i);
        if(l instanceof CameraLayer||l instanceof LightLayer||!l.enabled||!l.hasVideo||l.guideLayer||
           l.nullLayer||!active(l,t)||(solo&&!l.solo))continue;
        if(a.layers.length>=q.limit){a.truncated=true;break;}
        a.layers.push(describe(l));
    }
}
return JSON.stringify(a);
"""
)


def scene(ae, comp_id: int, time: float, layers=None, limit=32):
    return jsx(ae, _SCENE, comp=comp_id, time=time, layers=layers or [], limit=limit)


def map_time(ae, q: MapTime):
    result = jsx(ae, _MAPPING, comp=q.comp_id, path=q.layer_path, frames=q.frames)
    result["scope"] = (
        "Zero-based source frames, including fractional time. "
        "Frame blending, motion blur and time-based effects may sample other frames."
    )
    return result
