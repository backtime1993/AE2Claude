return (function () {
    var SCRIPT_NAME = "Opacity Marker Fade";
    var MARK_IN = "IN";
    var MARK_OUT = "OUT";
    var FADE_FRAMES = 30;

    function getActiveComp() {
        var item = app.project.activeItem;
        return (item && item instanceof CompItem) ? item : null;
    }

    function getMarkerProp(layer) {
        var p = null;
        try { p = layer.property("Marker"); } catch (e1) {}
        if (!p) {
            try { p = layer.property("ADBE Marker"); } catch (e2) {}
        }
        return p;
    }

    function getOpacityProp(layer) {
        var t = layer.property("ADBE Transform Group");
        return t ? t.property("ADBE Opacity") : null;
    }

    function addMarker(markerProp, t, comment) {
        markerProp.setValueAtTime(t, new MarkerValue(comment));
    }

    function buildExpression() {
        return [
            'var markIn = "IN";',
            'var markOut = "OUT";',
            'var inT = null;',
            'var outT = null;',
            '',
            'for (var i = 1; i <= marker.numKeys; i++) {',
            '  var m = marker.key(i);',
            '  if (m.comment == markIn) inT = m.time;',
            '  if (m.comment == markOut) outT = m.time;',
            '}',
            '',
            'var op = 100;',
            '',
            'if (inT !== null && time < inT) {',
            '  op = linear(time, inPoint, inT, 0, 100);',
            '}',
            '',
            'if (outT !== null && time > outT) {',
            '  op = Math.min(op, linear(time, outT, outPoint, 100, 0));',
            '}',
            '',
            'op = Math.max(0, Math.min(100, op));',
            'value * op / 100;'
        ].join("\n");
    }

    function applyToLayer(layer, comp) {
        if (!layer || layer.locked) return false;

        var markerProp = getMarkerProp(layer);
        var opacityProp = getOpacityProp(layer);
        if (!markerProp || !opacityProp || !opacityProp.canSetExpression) return false;

        var dur = layer.outPoint - layer.inPoint;
        if (dur <= 0) return false;

        var fadeTime = FADE_FRAMES * comp.frameDuration;
        var tIn = layer.inPoint + fadeTime;
        var tOut = layer.outPoint - fadeTime;

        if (tOut <= tIn) {
            tIn = layer.inPoint + dur / 3;
            tOut = layer.inPoint + dur * 2 / 3;
        }

        var times = [tIn, tOut];
        for (var q = 0; q < times.length; q++) {
            if (!markerProp.numKeys) break;
            var ki = markerProp.nearestKeyIndex(times[q]);
            if (Math.abs(markerProp.keyTime(ki) - times[q]) < 0.000001) {
                var comment = markerProp.keyValue(ki).comment;
                if (comment !== MARK_IN && comment !== MARK_OUT) {
                    alert("淡入淡出标记与已有标记重合，未修改图层：" + layer.name); return false;
                }
            }
        }
        for (var k = markerProp.numKeys; k >= 1; k--) {
            var comment = markerProp.keyValue(k).comment;
            if (comment === MARK_IN || comment === MARK_OUT) markerProp.removeKey(k);
        }
        addMarker(markerProp, tIn, MARK_IN);
        addMarker(markerProp, tOut, MARK_OUT);

        opacityProp.expression = buildExpression();
        opacityProp.expressionEnabled = true;

        return true;
    }

    var comp = getActiveComp();
    if (!comp) {
        alert("Please open a comp first.");
        return;
    }

    var layers = comp.selectedLayers;
    if (!layers || layers.length === 0) {
        alert("Please select one or more layers first.");
        return;
    }

    app.beginUndoGroup(SCRIPT_NAME);

    var count = 0;
    try {
    for (var i = 0; i < layers.length; i++) {
        if (applyToLayer(layers[i], comp)) count++;
    }

    } finally { app.endUndoGroup(); }

    if (count === 0) {
        alert("No editable selected layer was changed.");
    }
})();
