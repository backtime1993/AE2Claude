return (function () {
    var step=comp.frameDuration, frame=Math.round(comp.time/step), time=frame*step;
    var targets=[], written=0, errors=[];
    function visit(group) {
        for(var j=1;j<=group.numProperties;j++){
            var p=group.property(j);
            if(p.propertyType===PropertyType.INDEXED_GROUP || p.propertyType===PropertyType.NAMED_GROUP) visit(p);
            else if(p.propertyType===PropertyType.PROPERTY && p.canVaryOverTime && p.isTimeVarying)
                targets.push({prop:p, value:p.valueAtTime(time,true)});
        }
    }
    var layers=comp.selectedLayers;
    for(var i=0;i<layers.length;i++){
        if(layers[i].locked)return {ok:false,outcome:"not_started",error:"layer_locked"};
        visit(layers[i]);
    }
    if(!targets.length)return {ok:false,outcome:"not_started",error:"no_animated_properties"};
    if(cfg.dryRun)return {ok:true,outcome:"plan",targets:targets.length,frame:frame};
    for(var k=0;k<targets.length;k++){
        var p=targets[k].prop;
        try{
            p.setValueAtTime(time,targets[k].value);
            if(!p.numKeys || Math.abs(p.keyTime(p.nearestKeyIndex(time))/step-frame)>0.001)
                throw Error("key_time_readback_failed");
            written++;
        }catch(e){errors.push({property:p.name,error:String(e)});}
    }
    return {ok:errors.length===0,frame:frame,written:written,failed:errors,
        outcome:errors.length?(written?"partial":"inspect"):"executed",
        error:errors.length?"key_write_failed":null};
})();
