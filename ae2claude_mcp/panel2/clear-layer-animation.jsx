return (function () {
    var comp = app.project.activeItem;
    if (!(comp instanceof CompItem)) { return; }

    var sel = comp.selectedLayers || [];
    if (!sel.length) { return; }

    // default = 删除效果, ctrl = 清关键帧, alt = 清表达式
    var mode = (typeof __mode__ !== "undefined") ? __mode__ : "default";

    try {
        var ks = panelKeys;
        if (ks.altKey) {
            mode = "alt";
        } else if (ks.ctrlKey) {
            mode = "ctrl";
        }
    } catch (e) {}

    var isCtrl = (mode === "ctrl");
    var isAlt = (mode === "alt");

    var title = isCtrl ? "Clear Keyframes (Ctrl)" : (isAlt ? "Clear Expressions (Alt)" : "Remove Effects from Selected Layers");
    app.beginUndoGroup(title);

    function walk(p, fn) {
        try {
            if (p.propertyType === PropertyType.PROPERTY) {
                fn(p);
            } else {
                for (var i = 1; i <= p.numProperties; i++) {
                    walk(p.property(i), fn);
                }
            }
        } catch (e) {}
    }

    if (isAlt) {
        function clearExpr(prop) {
            try {
                if (prop.canSetExpression && (prop.expressionEnabled || prop.expression !== "")) {
                    prop.expression = "";
                    prop.expressionEnabled = false;
                }
            } catch (e) {}
        }

        for (var k = 0; k < sel.length; k++) {
            walk(sel[k], clearExpr);
        }

    } else if (isCtrl) {
        function clearKeys(prop) {
            try {
                if (prop.numKeys && prop.numKeys > 0) {
                    for (var n = prop.numKeys; n >= 1; n--) {
                        prop.removeKey(n);
                    }
                }
            } catch (e) {}
        }

        for (var a = 0; a < sel.length; a++) {
            walk(sel[a], clearKeys);
        }

    } else {
        for (var j = 0; j < sel.length; j++) {
            var layer = sel[j];
            var fx = layer.property("ADBE Effect Parade") || layer.property("Effects");

            if (fx) {
                for (var m = fx.numProperties; m >= 1; m--) {
                    try {
                        fx.property(m).remove();
                    } catch (e) {}
                }
            }
        }
    }

    app.endUndoGroup();
})();
