return (function() {
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) return;

    var sel = comp.selectedLayers;
    if (sel.length === 0) return;

    function write(prop, value) {
        if (!prop || prop.expressionEnabled) return;
        if (prop.isSeparationLeader && prop.dimensionsSeparated) {
            for (var d = 0; d < value.length; d++) write(prop.getSeparationFollower(d), value[d]);
        } else if (prop.numKeys > 0) prop.setValueAtTime(comp.time, value);
        else prop.setValue(value);
    }
    function vector(layer,x,y,z) { return layer.threeDLayer ? [x,y,z] : [x,y]; }
    app.beginUndoGroup("匹配父合成分辨率并回正");

    var parentW = comp.width;
    var parentH = comp.height;

    try {
    for (var i = 0; i < sel.length; i++) {
        var layer = sel[i];
        if (layer.locked || !layer.source || !layer.source.width || !layer.source.height) continue;

        var t = layer.property("ADBE Transform Group");
        if (layer.source instanceof CompItem) {
            layer.source.width = parentW;
            layer.source.height = parentH;
            write(t.property("ADBE Scale"), vector(layer,100,100,100));
            write(t.property("ADBE Anchor Point"), vector(layer,parentW/2,parentH/2,0));
            write(t.property("ADBE Position"), vector(layer,parentW/2,parentH/2,0));
        } else {
            var srcW = layer.source.width;
            var srcH = layer.source.height;
            write(t.property("ADBE Scale"), vector(layer,(parentW / srcW) * 100,(parentH / srcH) * 100,100));
            write(t.property("ADBE Anchor Point"), vector(layer,srcW/2,srcH/2,0));
            write(t.property("ADBE Position"), vector(layer,parentW/2,parentH/2,0));
        }
    }

    } finally { app.endUndoGroup(); }
})();
