/**  Set Comp Duration From Selected Layer(s)
 *   v1.0 – 2025-05-23
 *   作者：ChatGPT
 */

return (function () {
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) {
        return;
    }

    if (comp.selectedLayers.length === 0) {
        return;
    }

    app.beginUndoGroup("Set Comp Duration From Layers");
    try {

    var minIn  = Number.MAX_VALUE;
    var maxOut = -Number.MAX_VALUE;

    for (var i = 0; i < comp.selectedLayers.length; i++) {
        var l = comp.selectedLayers[i];
        minIn  = Math.min(minIn, l.inPoint, l.outPoint);
        maxOut = Math.max(maxOut, l.inPoint, l.outPoint);
    }

    if (maxOut - minIn < comp.frameDuration || maxOut - minIn > 10800) { return; }
    var markerKeys = [], markers = comp.markerProperty;
    for (var mk = 1; mk <= markers.numKeys; mk++) markerKeys.push({time:markers.keyTime(mk), value:markers.keyValue(mk)});
    comp.duration = maxOut - minIn;

    if (Math.abs(minIn) > 0.000001) {
        comp.time = 0;
        comp.displayStartTime += minIn;
        for (var j = 1; j <= comp.numLayers; j++) {
            var layer = comp.layer(j), wasLocked = layer.locked;
            try {
                if (wasLocked) layer.locked = false;
                layer.startTime -= minIn;
            } finally {
                if (wasLocked) layer.locked = true;
            }
        }
    }

    if (Math.abs(minIn) > 0.000001) {
        while (markers.numKeys) markers.removeKey(markers.numKeys);
        for (var mk = 0; mk < markerKeys.length; mk++) markers.setValueAtTime(markerKeys[mk].time - minIn, markerKeys[mk].value);
    }
    } finally { app.endUndoGroup(); }
})();
